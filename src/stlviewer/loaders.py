"""Loading 3D files of many formats into a single triangle mesh."""

from __future__ import annotations

import io
import logging
from pathlib import Path

import trimesh

log = logging.getLogger(__name__)

MESH_EXTENSIONS = frozenset({"stl", "obj", "ply", "off", "glb", "gltf", "3mf", "dae"})
CAD_EXTENSIONS = frozenset({"step", "stp", "iges", "igs", "brep"})
SUPPORTED_EXTENSIONS = MESH_EXTENSIONS | CAD_EXTENSIONS


class ModelLoadError(RuntimeError):
    """The file could not be turned into a renderable mesh."""


def load_model(path: Path) -> trimesh.Trimesh:
    """Load ``path`` and return one cleaned triangle mesh.

    Raises :class:`ModelLoadError` with a human readable reason when the file
    is unsupported, unreadable or contains no geometry.
    """
    suffix = path.suffix.lower().lstrip(".")
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ModelLoadError(f".{suffix} is not a supported 3D format")

    scene = _load_cad(path, suffix) if suffix in CAD_EXTENSIONS else _load_mesh(path)

    mesh = _to_mesh(scene)
    mesh = _clean(mesh)
    if len(mesh.faces) == 0:
        raise ModelLoadError("the file contains no triangles")
    return mesh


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
