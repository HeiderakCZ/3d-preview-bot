"""Mesh preparation: keep the geometry small enough to render quickly."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import trimesh

log = logging.getLogger(__name__)

# fast-simplification defaults to aggression 7, which is far too greedy for
# mechanical parts: thin walls collapse and flat faces end up folded.
QUADRIC_AGGRESSION = 3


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
    """Try several aggression levels, preferring the gentlest that can reach the target."""
    aggressions = (QUADRIC_AGGRESSION, 5, 7)
    has_aggression = True
    for aggression in aggressions:
        try:
            if has_aggression:
                reduced = mesh.simplify_quadric_decimation(
                    face_count=target, aggression=aggression
                )
            else:
                reduced = mesh.simplify_quadric_decimation(face_count=target)
        except TypeError:
            has_aggression = False
            try:
                reduced = mesh.simplify_quadric_decimation(face_count=target)
            except Exception as exc:  # noqa: BLE001 - optional dependency missing
                log.debug("quadric decimation unavailable (%s)", exc)
                return None
        except Exception as exc:  # noqa: BLE001 - optional dependency missing
            log.debug("quadric decimation unavailable (%s)", exc)
            return None
        if len(reduced.faces) == 0:
            continue
        if not _kept_shape(mesh, reduced):
            continue
        # Accept as soon as the target is reached; otherwise try harder.
        if len(reduced.faces) <= int(target * 1.2):
            return reduced
    return None


def _kept_shape(original: trimesh.Trimesh, reduced: trimesh.Trimesh) -> bool:
    """Guard against decimators that fold a broken mesh into a tangle.

    Surface area alone is not enough: a collapsed thin wall keeps most of its
    area while the enclosed volume falls apart, which is exactly what makes a
    preview look "see through".
    """
    area_before = float(original.area)
    area_after = float(reduced.area)
    if area_before > 0.0 and not 0.85 <= area_after / area_before <= 1.20:
        return False

    volume_before = _signed_volume(original)
    if abs(volume_before) > 1e-9:
        ratio = _signed_volume(reduced) / volume_before
        if not 0.85 <= ratio <= 1.20:
            return False

    before = np.asarray(original.extents, dtype=np.float64)
    after = np.asarray(reduced.extents, dtype=np.float64)
    ratio = after / np.maximum(before, 1e-9)
    return bool(np.all(ratio > 0.9) and np.all(ratio < 1.1))


def _signed_volume(mesh: trimesh.Trimesh) -> float:
    """Divergence theorem in three lines.

    ``Trimesh.volume`` goes through ``mass_properties`` and builds the full
    inertia integral — a couple of hundred megabytes of temporaries to read a
    single number.
    """
    corners = np.asarray(mesh.vertices, dtype=np.float64)[np.asarray(mesh.faces)]
    return float(
        np.einsum("ij,ij->i", corners[:, 0], np.cross(corners[:, 1], corners[:, 2])).sum()
        / 6.0
    )


def _cluster(mesh: trimesh.Trimesh, target: int) -> trimesh.Trimesh:
    """Cheap dependency free decimation by snapping vertices to a grid."""
    vertices, faces = cluster_decimate(
        np.asarray(mesh.vertices, dtype=np.float64),
        np.asarray(mesh.faces, dtype=np.int64),
        target,
    )
    if len(faces) == 0:
        return mesh
    return trimesh.Trimesh(vertices=vertices, faces=faces, process=False)


def cluster_decimate(
    vertices: np.ndarray, faces: np.ndarray, target: int
) -> tuple[np.ndarray, np.ndarray]:
    """Grid vertex clustering on plain arrays.

    Quality is below quadric decimation but it never fails, needs no compiler
    and works on a mesh that was never fully assembled — which is what the 3MF
    pipeline needs when a package holds millions of triangles.

    The grid resolution is searched so the result lands just under ``target``
    instead of being stuck at a fixed ladder of cell counts.

    Returns ``(vertices, faces)``; the input arrays are not modified.
    """
    vertices = np.asarray(vertices, dtype=np.float64)
    faces = np.asarray(faces, dtype=np.int64)
    if len(faces) <= target or len(vertices) == 0:
        return vertices, faces

    low = vertices.min(axis=0)
    span = np.maximum(vertices.max(axis=0) - low, 1e-12)

    # Faces of a surface grow roughly with cells squared, so this is a good
    # first guess; a few refinements land close to the budget.
    cells = max(8, int(np.sqrt(max(target, 4) / 2.0)))
    best: tuple[np.ndarray, np.ndarray] | None = None
    for _ in range(5):
        result = _cluster_at(vertices, faces, low, span, cells)
        if result is None:
            cells = max(8, int(cells * 1.5))
            continue
        if len(result[1]) <= target:
            if best is None or len(result[1]) > len(best[1]):
                best = result
            if len(result[1]) >= target * 0.7:
                break
            cells = int(cells * 1.25) + 1
        else:
            cells = max(8, int(cells * 0.8))

    if best is not None:
        return best
    coarse = _cluster_at(vertices, faces, low, span, 16)
    return coarse if coarse is not None else (vertices, faces)


def _cluster_at(vertices, faces, low, span, cells):
    cell = span / cells
    grid = np.floor((vertices - low) / cell).astype(np.int64)
    # Pack the three cell indices into one int64 and sort 1-D; np.unique with
    # axis=0 falls back to a memcmp sort over void rows and is far slower.
    packed = (grid[:, 0] << 42) | (grid[:, 1] << 21) | grid[:, 2]
    unique, inverse = np.unique(packed, return_inverse=True)
    flat_inverse = inverse
    new_faces = flat_inverse[faces]
    keep = (
        (new_faces[:, 0] != new_faces[:, 1])
        & (new_faces[:, 1] != new_faces[:, 2])
        & (new_faces[:, 0] != new_faces[:, 2])
    )
    kept = new_faces[keep]
    if len(kept) == 0:
        return None

    counts = np.bincount(flat_inverse, minlength=len(unique)).astype(np.float64)
    centroids = np.column_stack(
        [
            np.bincount(flat_inverse, weights=vertices[:, axis], minlength=len(unique))
            / np.maximum(counts, 1.0)
            for axis in range(3)
        ]
    )
    return centroids, kept
