"""One pipeline per file family, dispatched by extension.

    stl       binary reader, NumPy only, no Python object per triangle
    3mf       streaming XML reader straight out of the zip
    step/iges OpenCASCADE via cascadio
    other     trimesh

Each module exposes ``SUFFIXES`` and ``load(path, options)``.
"""

from __future__ import annotations

from types import ModuleType

from . import cad, mesh, stl, threemf
from .base import LoadOptions, ModelLoadError

MODULES: tuple[ModuleType, ...] = (stl, threemf, mesh, cad)


def build_registry() -> dict[str, ModuleType]:
    registry: dict[str, ModuleType] = {}
    for module in MODULES:
        for suffix in module.SUFFIXES:
            registry[suffix] = module
    return registry


__all__ = ["LoadOptions", "ModelLoadError", "build_registry", "MODULES"]
