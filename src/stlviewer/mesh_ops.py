"""Mesh preparation: keep the geometry small enough to render quickly."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import trimesh

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MeshInfo:
    faces: int
    rendered_faces: int
    vertices: int
    extents: tuple[float, float, float]

    def as_dict(self) -> dict[str, object]:
        return {
            "faces": self.faces,
            "rendered_faces": self.rendered_faces,
            "vertices": self.vertices,
            "extents": list(self.extents),
        }


def prepare_mesh(mesh: trimesh.Trimesh, max_faces: int) -> tuple[trimesh.Trimesh, MeshInfo]:
    """Return a mesh with at most ``max_faces`` triangles plus statistics."""
    source_faces = int(len(mesh.faces))
    if source_faces > max_faces:
        mesh = _reduce(mesh, max_faces)
        log.debug("decimated %d -> %d faces", source_faces, len(mesh.faces))

    extents = np.asarray(mesh.extents, dtype=np.float64)
    info = MeshInfo(
        faces=source_faces,
        rendered_faces=int(len(mesh.faces)),
        vertices=int(len(mesh.vertices)),
        extents=(float(extents[0]), float(extents[1]), float(extents[2])),
    )
    return mesh, info


def _reduce(mesh: trimesh.Trimesh, target: int) -> trimesh.Trimesh:
    """Quadric decimation when it keeps the shape, vertex clustering otherwise."""
    reduced = _quadric(mesh, target)
    if reduced is not None:
        return reduced
    return _cluster(mesh, target)


def _quadric(mesh: trimesh.Trimesh, target: int) -> trimesh.Trimesh | None:
    try:
        reduced = mesh.simplify_quadric_decimation(face_count=target)
    except Exception as exc:  # noqa: BLE001 - optional dependency missing
        log.debug("quadric decimation unavailable (%s)", exc)
        return None
    if len(reduced.faces) == 0:
        return None
    if not _kept_shape(mesh, reduced):
        log.debug("quadric decimation distorted the mesh, clustering instead")
        return None
    return reduced


def _kept_shape(original: trimesh.Trimesh, reduced: trimesh.Trimesh) -> bool:
    """Guard against decimators that fold a broken mesh into a tangle."""
    area_before = float(original.area)
    area_after = float(reduced.area)
    if area_before > 0.0 and not 0.75 <= area_after / area_before <= 1.30:
        return False
    before = np.asarray(original.extents, dtype=np.float64)
    after = np.asarray(reduced.extents, dtype=np.float64)
    ratio = after / np.maximum(before, 1e-9)
    return bool(np.all(ratio > 0.9) and np.all(ratio < 1.1))


def _cluster(mesh: trimesh.Trimesh, target: int) -> trimesh.Trimesh:
    """Cheap dependency free decimation by snapping vertices to a grid.

    Quality is below quadric decimation but it never fails and needs no
    compiler, which keeps the Docker image portable (including ARM).
    """
    vertices = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces, dtype=np.int64)
    low = vertices.min(axis=0)
    span = np.maximum(vertices.max(axis=0) - low, 1e-12)

    for cells in (192, 160, 128, 96, 72, 56, 44, 32, 24, 16):
        cell = span / cells
        keys = np.floor((vertices - low) / cell).astype(np.int64)
        unique, inverse = np.unique(keys, axis=0, return_inverse=True)
        new_faces = inverse.reshape(-1)[faces]
        keep = (
            (new_faces[:, 0] != new_faces[:, 1])
            & (new_faces[:, 1] != new_faces[:, 2])
            & (new_faces[:, 0] != new_faces[:, 2])
        )
        kept = new_faces[keep]
        if len(kept) == 0:
            continue
        if len(kept) <= target or cells == 16:
            counts = np.bincount(inverse.reshape(-1), minlength=len(unique)).astype(np.float64)
            centroids = np.column_stack(
                [
                    np.bincount(
                        inverse.reshape(-1), weights=vertices[:, axis], minlength=len(unique)
                    )
                    / np.maximum(counts, 1.0)
                    for axis in range(3)
                ]
            )
            reduced = trimesh.Trimesh(vertices=centroids, faces=kept, process=True)
            if len(reduced.faces) > 0:
                return reduced
    return mesh
