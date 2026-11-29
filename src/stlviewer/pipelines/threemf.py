"""3MF pipeline: a regex fast path over a streamed zip member.

A 3MF file is a zip with an XML model inside, and a 12 MB package can expand to
well over 100 MB of XML. Parsing it through a generic XML API costs one Python
object per element; this module instead scans fixed size chunks with compiled
byte regexes and converts whole runs of numbers with NumPy, so the peak memory
is dominated by the output arrays (float32 vertices, uint32 faces) rather than
by the document.

Anything unusual in the file (attribute order, single quotes, child element
syntax) makes the fast path bail out and the lxml fallback takes over.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh
from lxml import etree

from .base import LoadOptions, ModelLoadError

SUFFIXES = frozenset({"3mf"})

# Streaming window. Tests shrink this to prove chunk boundaries are handled.
CHUNK = 1 << 20

MAX_PARTS = 5000
MAX_DEPTH = 32
# A legitimate 3MF rarely compresses better than ~200:1.
MAX_RATIO = 500

UNITS = {
    "micron": 0.001,
    "millimeter": 1.0,
    "centimeter": 10.0,
    "inch": 25.4,
    "foot": 304.8,
    "meter": 1000.0,
}

CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"

Transform = tuple[np.ndarray, np.ndarray]

# Canonical slicer output: attributes in x, y, z order, double quotes.
_VERTEX_FAST = re.compile(rb'<vertex\s+x="([^"]+)"\s+y="([^"]+)"\s+z="([^"]+)"')
_TRIANGLE_FAST = re.compile(rb'<triangle\s+v1="(\d+)"\s+v2="(\d+)"\s+v3="(\d+)"')
_VERTEX_ANY = re.compile(rb"<vertex\b")
_TRIANGLE_ANY = re.compile(rb"<triangle\b")

_STRUCT = re.compile(
    rb"<object\b([^>]*)>|</object\s*>|<item\b([^>]*?)/?>|<component\b([^>]*?)/?>"
    rb"|<model\b([^>]*)>"
)
_ATTR = re.compile(rb'([\w:.-]+)\s*=\s*"([^"]*)"')


# Tests flip this to compare the two readers on identical input.
FORCE_FALLBACK = False


class _Fallback(RuntimeError):
    """The fast path met a construct it does not understand."""


@dataclass(frozen=True)
class _Ref:
    object_id: str
    part: str | None
    transform: Transform | None


def load(path: Path, options: LoadOptions) -> trimesh.Trimesh:
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ModelLoadError("the 3MF package is not a readable archive") from exc

    with archive:
        _check_package(archive, options)
        part = _model_part(archive)
        try:
            if FORCE_FALLBACK:
                raise _Fallback("forced")
            parser = _FastParser(archive, part, options)
        except _Fallback:
            parser = _FallbackParser(archive, part, options)
    return parser.build()


# --------------------------------------------------------------------- package


def _check_package(archive: zipfile.ZipFile, options: LoadOptions) -> None:
    parts = [info for info in archive.infolist() if not info.is_dir()]
    if len(parts) > MAX_PARTS:
        raise ModelLoadError(f"the package contains {len(parts)} parts, which is too many")
    declared = sum(info.file_size for info in parts)
    if declared > options.max_uncompressed_bytes:
        limit = options.max_uncompressed_bytes / (1024 * 1024)
        raise ModelLoadError(
            f"the package expands to more than {limit:.1f} MB, refusing to open it"
        )
    compressed = sum(info.compress_size for info in parts)
    if compressed > 0 and declared / compressed > MAX_RATIO and declared > 32 * 1024 * 1024:
        raise ModelLoadError("the package is compressed in a way that looks like an archive bomb")


def _model_part(archive: zipfile.ZipFile) -> str:
    names = set(archive.namelist())
    try:
        relationships = etree.fromstring(archive.read("_rels/.rels"))
    except (KeyError, etree.XMLSyntaxError):
        relationships = None

    if relationships is not None:
        for relationship in relationships:
            kind = relationship.get("Type") or ""
            if not kind.endswith("/3dmodel"):
                continue
            target = (relationship.get("Target") or "").lstrip("/")
            if target in names:
                return target

    for name in names:
        if name.lower().endswith(".model"):
            return name
    raise ModelLoadError("the package contains no 3D model part")


# ------------------------------------------------------------------ structure


class _Parser:
    """Shared bookkeeping for both parsers."""

    def __init__(self, archive: zipfile.ZipFile, root: str, options: LoadOptions) -> None:
        self.archive = archive
        self.root = root
        self.options = options
        self.objects: dict[tuple[str, str], tuple[np.ndarray, np.ndarray]] = {}
        self.types: dict[tuple[str, str], str] = {}
        self.components: dict[tuple[str, str], list[_Ref]] = {}
        self.items: list[tuple[str, str | None, Transform | None]] = []
        self.unit = "millimeter"

    # -- assembly ---------------------------------------------------------

    def build(self) -> trimesh.Trimesh:
        items = self.items or [
            (object_id, part, None) for (part, object_id) in self.objects
        ]
        if not items:
            raise ModelLoadError("the package contains no printable geometry")

        printable = [item for item in items if self._is_printable(item)]
        if printable:
            items = printable

        scale = UNITS.get(self.unit, 1.0)
        pieces: list[tuple[np.ndarray, np.ndarray]] = []
        for object_id, part, transform in items:
            self._collect(object_id, part or self.root, transform, pieces, frozenset(), 0)

        if not pieces:
            raise ModelLoadError("the package contains no printable geometry")

        pieces = self._decimate(pieces)
        vertices, faces = _merge(pieces)
        vertices *= scale
        return trimesh.Trimesh(vertices=vertices, faces=faces, process=False, metadata={"indexed": True})

    def _is_printable(self, item) -> bool:
        object_id, part, _ = item
        kind = self.types.get((part or self.root, object_id), "model")
        return kind not in {"support", "other"}

    def _collect(self, object_id, part, transform, out, seen, depth) -> None:
        key = (part, object_id)
        if depth > MAX_DEPTH or key in seen:
            return  # component cycle or absurd nesting
        seen = seen | {key}

        geometry = self.objects.get(key)
        if geometry is not None:
            vertices, faces = geometry
            if len(faces):
                if int(faces.max()) >= len(vertices):
                    raise ModelLoadError(
                        "the model references vertices that do not exist"
                    )
                if transform is not None:
                    vertices = vertices @ transform[0] + transform[1]
                out.append((vertices, faces))

        for reference in self.components.get(key, ()):
            child_part = reference.part or part
            self._collect(
                reference.object_id,
                child_part,
                _compose(reference.transform, transform),
                out,
                seen,
                depth + 1,
            )

    def _decimate(self, pieces: list[tuple[np.ndarray, np.ndarray]]):
        total = sum(len(faces) for _, faces in pieces)
        if total <= self.options.max_triangles:
            return pieces

        from ..mesh_ops import cluster_decimate

        budget = self.options.max_triangles
        reduced = []
        for vertices, faces in pieces:
            share = max(64, int(budget * len(faces) / total))
            reduced.append(cluster_decimate(vertices, faces, share))
        return reduced


def _merge(pieces):
    if len(pieces) == 1:
        return pieces[0]
    vertices = np.concatenate([piece[0] for piece in pieces])
    offsets = np.cumsum([0] + [len(piece[0]) for piece in pieces[:-1]])
    faces = np.concatenate(
        [piece[1] + offset for piece, offset in zip(pieces, offsets, strict=True)]
    )
    return vertices, faces


# ---------------------------------------------------------------- fast parser


class _FastParser(_Parser):
    """Chunked scan with byte regexes, no XML tree is ever built."""

    def __init__(self, archive, root, options) -> None:
        super().__init__(archive, root, options)
        self._pending: list[str] = []
        self._done: set[str] = set()
        self._parse_part(root)
        while self._pending:
            self._parse_part(self._pending.pop())

    def _parse_part(self, part: str) -> None:
        if part in self._done:
            return
        self._done.add(part)
        try:
            handle = self.archive.open(part)
        except KeyError as exc:
            raise ModelLoadError(f"the package is missing {part}") from exc

        reader = _PartReader(self, part)
        read = 0
        with handle:
            while True:
                chunk = handle.read(CHUNK)
                if not chunk:
                    break
                read += len(chunk)
                if read > self.options.max_uncompressed_bytes:
                    limit = self.options.max_uncompressed_bytes // (1024 * 1024)
                    raise ModelLoadError(f"the model part is larger than {limit} MB")
                reader.feed(chunk)
        reader.finish()


class _PartReader:
    def __init__(self, parser: _FastParser, part: str) -> None:
        self.parser = parser
        self.part = part
        self.carry = b""
        self.object_id: str | None = None
        self.vertices: list[np.ndarray] = []
        self.faces: list[np.ndarray] = []
        self.vertex_count = 0
        self.face_count = 0

    # -- streaming --------------------------------------------------------

    def feed(self, chunk: bytes) -> None:
        buffer = self.carry + chunk
        cut = buffer.rfind(b">") + 1
        if cut == 0:
            self.carry = buffer
            return
        self.carry = buffer[cut:]
        self._scan(buffer[:cut])

    def finish(self) -> None:
        if self.carry:
            self._scan(self.carry)
        self.carry = b""
        self._close_object()

    def _scan(self, segment: bytes) -> None:
        position = 0
        for match in _STRUCT.finditer(segment):
            if match.start() > position:
                self._geometry(segment[position : match.start()])
            self._structure(match)
            position = match.end()
        if position < len(segment):
            self._geometry(segment[position:])

    def _geometry(self, segment: bytes) -> None:
        if self.object_id is None or not segment:
            return

        vertices = _VERTEX_FAST.findall(segment)
        if len(vertices) != len(_VERTEX_ANY.findall(segment)):
            raise _Fallback("vertex attributes are not in x, y, z order")
        if vertices:
            block = np.array(vertices, dtype=np.float32)
            self.vertices.append(block.reshape(-1))
            self.vertex_count += len(vertices)

        triangles = _TRIANGLE_FAST.findall(segment)
        if len(triangles) != len(_TRIANGLE_ANY.findall(segment)):
            raise _Fallback("triangle attributes are not in v1, v2, v3 order")
        if triangles:
            block = np.array(triangles, dtype=np.uint32)
            self.faces.append(block.reshape(-1))
            self.face_count += len(triangles)

        if self.vertex_count > self.parser.options.max_input_faces * 3:
            raise ModelLoadError(
                f"the model has more than {self.parser.options.max_input_faces:,} triangles, "
                "which is too dense for this server"
            )
        if self.face_count > self.parser.options.max_input_faces:
            raise ModelLoadError(
                f"the model has more than {self.parser.options.max_input_faces:,} triangles, "
                "which is too dense for this server"
            )

    def _structure(self, match: re.Match) -> None:
        attributes = match.group(1)
        if attributes is not None:
            self._open_object(attributes)
            return
        if match.group(2) is not None:
            self._item(match.group(2))
            return
        if match.group(3) is not None:
            self._component(match.group(3))
            return
        if match.group(4) is not None:
            unit = _text(_attrs(match.group(4)).get(b"unit"))
            if unit:
                self.parser.unit = unit
            return
        self._close_object()

    def _open_object(self, raw: bytes) -> None:
        self._close_object()
        attributes = _attrs(raw)
        object_id = _text(attributes.get(b"id"))
        if object_id is None:
            raise _Fallback("object without an id")
        self.object_id = object_id

    def _close_object(self) -> None:
        if self.object_id is None:
            return
        key = (self.part, self.object_id)
        if self.vertices and self.faces:
            vertices = np.concatenate(self.vertices).reshape(-1, 3)
            faces = np.concatenate(self.faces).reshape(-1, 3)
            self.parser.objects[key] = (vertices, faces)
        self.parser.types.setdefault(key, "model")
        self.object_id = None
        self.vertices = []
        self.faces = []
        self.vertex_count = 0
        self.face_count = 0

    def _component(self, raw: bytes) -> None:
        if self.object_id is None:
            return
        attributes = _attrs(raw)
        reference = _ref(attributes, default_part=None)
        if reference is None:
            return
        self.parser.components.setdefault((self.part, self.object_id), []).append(reference)
        if reference.part:
            self.parser._pending.append(reference.part)

    def _item(self, raw: bytes) -> None:
        attributes = _attrs(raw)
        reference = _ref(attributes, default_part=None)
        if reference is None:
            return
        self.parser.items.append((reference.object_id, reference.part, reference.transform))


# ------------------------------------------------------------ fallback parser


class _FallbackParser(_Parser):
    """lxml based reader for files the fast path refuses."""

    def __init__(self, archive, root, options) -> None:
        super().__init__(archive, root, options)
        self._parse_part(root, None)

    def _parse_part(self, part: str, parent: str | None) -> None:
        try:
            handle = self.archive.open(part)
        except KeyError as exc:
            raise ModelLoadError(f"the package is missing {part}") from exc

        pending: list[str] = []
        current: tuple[str, str] | None = None
        vertices: list[float] = []
        faces: list[int] = []
        seen_faces = 0

        with handle:
            try:
                events = etree.iterparse(handle, events=("start", "end"), huge_tree=True)
                for event, element in events:
                    tag = element.tag if isinstance(element.tag, str) else ""
                    name = tag[len(CORE) :] if tag.startswith(CORE) else tag.rsplit("}", 1)[-1]
                    if event == "start":
                        if name == "object":
                            current = (part, element.get("id") or "")
                            vertices, faces = [], []
                        elif name == "model":
                            self.unit = element.get("unit") or self.unit
                        continue

                    if name == "vertex":
                        vertices.extend(
                            [
                                float(element.get("x") or 0.0),
                                float(element.get("y") or 0.0),
                                float(element.get("z") or 0.0),
                            ]
                        )
                    elif name == "triangle":
                        faces.extend(
                            [
                                int(element.get("v1") or 0),
                                int(element.get("v2") or 0),
                                int(element.get("v3") or 0),
                            ]
                        )
                        seen_faces += 1
                        if seen_faces > self.options.max_input_faces * 4:
                            raise ModelLoadError("the model is too dense for this server")
                    elif name == "component" and current is not None:
                        reference = _element_ref(element)
                        if reference is not None:
                            self.components.setdefault(current, []).append(reference)
                            if reference.part:
                                pending.append(reference.part)
                    elif name == "item":
                        reference = _element_ref(element)
                        if reference is not None:
                            self.items.append(
                                (reference.object_id, reference.part, reference.transform)
                            )
                    elif name == "object" and current is not None:
                        key = current
                        if faces:
                            self.objects[key] = (
                                np.array(vertices, dtype=np.float32).reshape(-1, 3),
                                np.array(faces, dtype=np.uint32).reshape(-1, 3),
                            )
                        self.types.setdefault(key, element.get("type") or "model")
                        current = None
                    element.clear()
            except etree.XMLSyntaxError as exc:
                raise ModelLoadError(f"the model inside the package is malformed: {exc}") from exc

        for path in pending:
            if path not in self._visited():
                self._parse_part(path, part)

    def _visited(self) -> set[str]:
        return {part for part, _ in self.objects}


# -------------------------------------------------------------------- helpers


def _attrs(raw: bytes) -> dict[bytes, bytes]:
    return {key.lower(): value for key, value in _ATTR.findall(raw)}


def _text(value: bytes | None) -> str | None:
    if value is None:
        return None
    text = value.decode("utf-8", "replace").strip()
    return text or None


def _ref(attributes: dict[bytes, bytes], default_part: str | None) -> _Ref | None:
    object_id = _text(attributes.get(b"objectid"))
    if object_id is None:
        return None
    part = _text(attributes.get(b"p:path")) or _text(attributes.get(b"path"))
    if part is not None:
        part = part.lstrip("/")
    return _Ref(object_id, part or default_part, _transform(_text(attributes.get(b"transform"))))


def _element_ref(element) -> _Ref | None:
    object_id = element.get("objectid")
    if not object_id:
        return None
    part = element.get("{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path")
    return _Ref(object_id, part.lstrip("/") if part else None, _transform(element.get("transform")))


def _transform(text: str | None) -> Transform | None:
    if not text:
        return None
    values = text.split()
    if len(values) != 12:
        return None
    try:
        numbers = [float(value) for value in values]
    except ValueError:
        return None
    rotation = np.array(numbers[:9], dtype=np.float64).reshape(3, 3)
    return rotation, np.array(numbers[9:], dtype=np.float64)


def _compose(inner: Transform | None, outer: Transform | None) -> Transform | None:
    """Apply ``inner`` first, then ``outer`` (3MF uses row vectors)."""
    if inner is None:
        return outer
    if outer is None:
        return inner
    return inner[0] @ outer[0], inner[1] @ outer[0] + outer[1]
