"""Loading 3D files of many formats into a single triangle mesh."""

from __future__ import annotations

import io
import logging
import struct
import zipfile
from pathlib import Path

import trimesh

log = logging.getLogger(__name__)

# 3MF is a zip container: refuse archives that expand into gigabytes.
MAX_ARCHIVE_ENTRIES = 5000

MESH_EXTENSIONS = frozenset({"stl", "obj", "ply", "off", "glb", "gltf", "3mf", "dae"})
CAD_EXTENSIONS = frozenset({"step", "stp", "iges", "igs", "brep"})
SUPPORTED_EXTENSIONS = MESH_EXTENSIONS | CAD_EXTENSIONS


class ModelLoadError(RuntimeError):
    """The file could not be turned into a renderable mesh."""


def load_model(
    path: Path,
    *,
    max_uncompressed_bytes: int = 256 * 1024 * 1024,
    max_input_faces: int = 4_000_000,
) -> trimesh.Trimesh:
    """Load ``path`` and return one cleaned triangle mesh.

    Raises :class:`ModelLoadError` with a human readable reason when the file
    is unsupported, unreadable or contains no geometry.
    """
    suffix = path.suffix.lower().lstrip(".")
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ModelLoadError(f".{suffix} is not a supported 3D format")

    if suffix == "stl":
        _guard_stl(path, max_input_faces)
    elif suffix == "3mf":
        _guard_archive(path, max_uncompressed_bytes)

    scene = _load_cad(path, suffix) if suffix in CAD_EXTENSIONS else _load_mesh(path)

    mesh = _to_mesh(scene)
    mesh = _clean(mesh)
    if len(mesh.faces) == 0:
        raise ModelLoadError("the file contains no triangles")
    return mesh


def _guard_stl(path: Path, max_faces: int) -> None:
    """Reject a hopelessly dense binary STL before trimesh allocates anything.

    A binary STL stores its triangle count in bytes 80-84, so the decision
    costs one read instead of a gigabyte of RAM.
    """
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            header = handle.read(84)
    except OSError:
        return
    if len(header) < 84:
        return
    count = struct.unpack("<I", header[80:84])[0]
    expected = 84 + 50 * count
    if size < expected or size - expected > 4096:
        return  # not a binary STL (ASCII files start with "solid")
    if count > max_faces:
        raise ModelLoadError(
            f"the mesh has {count:,} triangles, more than this server renders "
            f"({max_faces:,})"
        )


def _guard_archive(path: Path, max_uncompressed_bytes: int) -> None:
    """Decompress the archive into the void while counting, so a lying header
    cannot sneak a zip bomb past us."""
    try:
        with zipfile.ZipFile(path) as archive:
            entries = [entry for entry in archive.infolist() if not entry.is_dir()]
            if len(entries) > MAX_ARCHIVE_ENTRIES:
                raise ModelLoadError(
                    f"the file contains {len(entries)} parts, which is too many"
                )
            total = 0
            chunk_size = 1024 * 1024
            for entry in entries:
                with archive.open(entry) as handle:
                    while chunk := handle.read(chunk_size):
                        total += len(chunk)
                        if total > max_uncompressed_bytes:
                            limit = max_uncompressed_bytes // (1024 * 1024)
                            raise ModelLoadError(
                                f"the file expands to more than {limit} MB, refusing to open it"
                            )
    except ModelLoadError:
        raise
    except (zipfile.BadZipFile, OSError):
        # Not our problem: trimesh will report the broken file itself.
        log.debug("archive guard could not inspect %s", path.name)


def _load_mesh(path: Path) -> trimesh.Scene:
    try:
        return trimesh.load(str(path), force="scene", process=False)
    except Exception as exc:  # noqa: BLE001 - trimesh raises many types
        raise ModelLoadError(f"could not read the file: {exc}") from exc


def _load_cad(path: Path, suffix: str) -> trimesh.Scene:
    """STEP/IGES/BREP -> GLB via OpenCASCADE (cascadio), then into trimesh."""
    try:
        import cascadio
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise ModelLoadError("CAD support needs the 'cascadio' package") from exc

    kind = "step" if suffix in {"step", "stp", "brep"} else "iges"
    try:
        glb = cascadio.load(path.read_bytes(), file_type=kind)
    except Exception as exc:  # noqa: BLE001
        raise ModelLoadError(f"could not convert the CAD file: {exc}") from exc

    try:
        return trimesh.load(io.BytesIO(glb), file_type="glb", force="scene", process=False)
    except Exception as exc:  # noqa: BLE001
        raise ModelLoadError(f"could not read the converted geometry: {exc}") from exc


def _to_mesh(scene: trimesh.Trimesh | trimesh.Scene | None) -> trimesh.Trimesh:
    if scene is None:
        raise ModelLoadError("the file is empty")
    if isinstance(scene, trimesh.Trimesh):
        return scene

    parts: list[trimesh.Trimesh] = []
    try:
        dumped = scene.dump(concatenate=False)
    except Exception:  # noqa: BLE001 - broken scene graph
        dumped = list(scene.geometry.values())
    for geometry in dumped:
        if isinstance(geometry, trimesh.Trimesh) and len(geometry.faces) > 0:
            parts.append(geometry)

    if not parts:
        raise ModelLoadError("the file contains no triangle geometry")
    if len(parts) == 1:
        return parts[0]
    log.debug("merging %d parts into one mesh", len(parts))
    return trimesh.util.concatenate(parts)


def _clean(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Merge the per-face vertex soup that STL/OBJ files arrive as.

    ``Trimesh.process(validate=True)`` is avoided on purpose: it reaches for
    SciPy through ``fix_normals`` and fails silently on a minimal install.
    Everything below is NumPy only.
    """
    mesh = mesh.copy()
    try:
        mesh.remove_infinite_values()
    except Exception:  # noqa: BLE001 - best effort
        log.debug("could not drop non finite vertices")
    try:
        mesh.merge_vertices()
        mesh.update_faces(mesh.nondegenerate_faces())
        mesh.remove_unreferenced_vertices()
    except Exception:  # noqa: BLE001 - best effort
        log.debug("vertex cleanup failed, keeping raw geometry")
    return mesh
