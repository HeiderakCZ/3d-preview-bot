"""Load any supported 3D file through the right pipeline."""

from __future__ import annotations

import logging
from pathlib import Path

import trimesh

from .pipelines import LoadOptions, ModelLoadError, build_registry

log = logging.getLogger(__name__)

PIPELINES = build_registry()
SUPPORTED_EXTENSIONS = frozenset(PIPELINES)

__all__ = ["ModelLoadError", "SUPPORTED_EXTENSIONS", "load_model"]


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
    pipeline = PIPELINES.get(suffix)
    if pipeline is None:
        raise ModelLoadError(f".{suffix} is not a supported 3D format")

    options = LoadOptions(
        max_uncompressed_bytes=max_uncompressed_bytes,
        max_input_faces=max_input_faces,
    )
    log.debug("loading %s with the %s pipeline", path.name, pipeline.__name__)
    mesh = pipeline.load(path, options)

    mesh = _clean(mesh)
    if len(mesh.faces) == 0:
        raise ModelLoadError("the file contains no triangles")
    return mesh


def _clean(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Merge the per-face vertex soup that STL files arrive as.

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
        # Indexed formats (3MF) already share vertices; re-merging them is a
        # large allocation for no benefit.
        if not mesh.metadata.get("indexed"):
            # 3 digits = 1 um, which keeps trimesh on its fast uint64 hash path
            # instead of a 24 byte structured sort of every vertex.
            mesh.merge_vertices(digits_vertex=3)
        mesh.update_faces(mesh.nondegenerate_faces())
        mesh.remove_unreferenced_vertices()
    except Exception:  # noqa: BLE001 - best effort
        log.debug("vertex cleanup failed, keeping raw geometry")
    return mesh
