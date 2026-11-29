"""Generic mesh pipeline: everything trimesh reads well on its own."""

from __future__ import annotations

from pathlib import Path

import trimesh

from .base import LoadOptions, ModelLoadError, to_mesh

SUFFIXES = frozenset({"obj", "ply", "off", "glb", "gltf", "dae"})


def load(path: Path, options: LoadOptions) -> trimesh.Trimesh:
    try:
        scene = trimesh.load(str(path), force="scene", process=False)
    except Exception as exc:  # noqa: BLE001 - trimesh raises many types
        raise ModelLoadError(f"could not read the file: {exc}") from exc
    return to_mesh(scene)
