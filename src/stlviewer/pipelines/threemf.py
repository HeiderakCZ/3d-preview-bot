"""3MF pipeline: stream the model XML straight out of the package.

A 3MF file is a zip with an XML model inside. The generic loader builds a
Python list of every coordinate before it hands anything to NumPy, which for a
12 MB package means hundreds of megabytes of short lived objects — that is what
was killing the render worker. Walking the XML with ``iterparse`` and appending
into ``array`` buffers keeps the peak close to the final mesh.
"""

from __future__ import annotations

import array
import zipfile
from pathlib import Path

import numpy as np
import trimesh
from lxml import etree

from .base import LoadOptions, ModelLoadError

SUFFIXES = frozenset({"3mf"})

CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
TAG_VERTEX = CORE + "vertex"
TAG_TRIANGLE = CORE + "triangle"
TAG_OBJECT = CORE + "object"
TAG_COMPONENT = CORE + "component"
TAG_ITEM = CORE + "item"
TAG_MODEL = CORE + "model"
MAX_PARTS = 5000

# 3MF stores millimetres unless the model says otherwise.
UNITS = {
    "micron": 0.001,
    "millimeter": 1.0,
    "centimeter": 10.0,
    "inch": 25.4,
    "foot": 304.8,
    "meter": 1000.0,
}

Transform = tuple[np.ndarray, np.ndarray]


def load(path: Path, options: LoadOptions) -> trimesh.Trimesh:
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ModelLoadError("the 3MF package is not a readable archive") from exc

    with archive:
        _guard_package(archive, options.max_uncompressed_bytes)
        part = _model_part(archive)
        try:
            with archive.open(part) as handle:
                objects, components, items, unit = _parse(handle, options)
        except etree.XMLSyntaxError as exc:
            raise ModelLoadError(f"the model inside the package is malformed: {exc}") from exc

    return _assemble(objects, components, items, UNITS.get(unit, 1.0))


def _guard_package(archive: zipfile.ZipFile, limit: int) -> None:
    parts = [info for info in archive.infolist() if not info.is_dir()]
    if len(parts) > MAX_PARTS:
        raise ModelLoadError(f"the package contains {len(parts)} parts, which is too many")
    declared = sum(info.file_size for info in parts)
    if declared > limit:
        raise ModelLoadError(
            f"the package expands to {declared / (1024 * 1024):.0f} MB, refusing to open it"
        )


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


def _parse(handle, options: LoadOptions):
    objects: dict[str, tuple[array.array, array.array]] = {}
    components: dict[str, list[tuple[str, Transform | None]]] = {}
    items: list[tuple[str, Transform | None]] = []
    unit = "millimeter"
    current: str | None = None
    vertices = array.array("f")
    faces = array.array("i")
    faces_seen = 0

    for event, element in etree.iterparse(handle, events=("start", "end"), huge_tree=True):
        tag = element.tag
        if event == "start":
            if tag == TAG_OBJECT:
                current = element.get("id")
                vertices = array.array("f")
                faces = array.array("i")
            elif tag == TAG_MODEL:
                unit = element.get("unit") or unit
            continue

        if tag == TAG_VERTEX:
            vertices.extend(
                (
                    float(element.get("x") or 0.0),
                    float(element.get("y") or 0.0),
                    float(element.get("z") or 0.0),
                )
            )
        elif tag == TAG_TRIANGLE:
            try:
                faces.extend(
                    (
                        int(element.get("v1") or 0),
                        int(element.get("v2") or 0),
                        int(element.get("v3") or 0),
                    )
                )
            except ValueError as exc:
                raise ModelLoadError("the model contains a broken triangle") from exc
            faces_seen += 1
            if faces_seen > options.max_input_faces:
                raise ModelLoadError(
                    f"the model has more than {options.max_input_faces:,} triangles, "
                    "which is too dense for this server"
                )
        elif tag == TAG_COMPONENT:
            if current is not None:
                components.setdefault(current, []).append(
                    (element.get("objectid") or "", _transform(element.get("transform")))
                )
        elif tag == TAG_ITEM:
            items.append((element.get("objectid") or "", _transform(element.get("transform"))))
        elif tag == TAG_OBJECT:
            if current is not None:
                objects[current] = (vertices, faces)
            current = None

        element.clear()

    return objects, components, items, unit


def _assemble(objects, components, items, unit_scale: float) -> trimesh.Trimesh:
    if not items:
        items = [(object_id, None) for object_id in objects]

    meshes: list[trimesh.Trimesh] = []
    for object_id, transform in items:
        _collect(object_id, transform, objects, components, meshes, unit_scale, frozenset())

    if not meshes:
        raise ModelLoadError("the package contains no printable geometry")
    if len(meshes) == 1:
        return meshes[0]
    return trimesh.util.concatenate(meshes)


def _collect(object_id, transform, objects, components, out, unit_scale, seen) -> None:
    if not object_id or object_id in seen:
        return  # a cycle in the component graph
    seen = seen | {object_id}

    geometry = objects.get(object_id)
    if geometry is not None:
        raw_vertices, raw_faces = geometry
        if len(raw_faces) >= 3:
            vertices = (
                np.frombuffer(raw_vertices, dtype=np.float32).reshape(-1, 3).astype(np.float64)
                * unit_scale
            )
            faces = np.frombuffer(raw_faces, dtype=np.int32).reshape(-1, 3).astype(np.int64)
            faces = faces[faces.max(axis=1) < len(vertices)]  # drop out of range indices
            if len(faces):
                if transform is not None:
                    vertices = vertices @ transform[0] + transform[1]
                out.append(trimesh.Trimesh(vertices=vertices, faces=faces, process=False))

    for child_id, child_transform in components.get(object_id, ()):
        _collect(
            child_id,
            _compose(child_transform, transform),
            objects,
            components,
            out,
            unit_scale,
            seen,
        )


def _compose(inner: Transform | None, outer: Transform | None) -> Transform | None:
    """Apply ``inner`` first, then ``outer`` (3MF uses row vectors)."""
    if inner is None:
        return outer
    if outer is None:
        return inner
    return inner[0] @ outer[0], inner[1] @ outer[0] + outer[1]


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
    return np.array(numbers[:9], dtype=np.float64).reshape(3, 3), np.array(
        numbers[9:], dtype=np.float64
    )


def _tag(element) -> str:
    tag = element.tag
    if not isinstance(tag, str):
        return ""
    return tag[len(CORE) :] if tag.startswith(CORE) else tag.rsplit("}", 1)[-1]
