"""Shared pieces for the per-format pipelines."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import trimesh


class ModelLoadError(RuntimeError):
    """The file could not be turned into a renderable mesh."""


@dataclass(frozen=True)
class LoadOptions:
    """Limits that every pipeline has to respect."""

    max_uncompressed_bytes: int = 256 * 1024 * 1024
    max_input_faces: int = 4_000_000
    # Meshes above this are clustered before they ever reach the renderer.
    max_triangles: int = 300_000


def to_mesh(scene: trimesh.Trimesh | trimesh.Scene | None) -> trimesh.Trimesh:
    """Collapse whatever a loader returned into a single triangle mesh."""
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
    return trimesh.util.concatenate(parts)


def read_bytes(path: Path, error: str = "could not read the file") -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ModelLoadError(f"{error}: {exc}") from exc
