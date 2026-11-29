"""CAD pipeline: STEP / IGES / BREP through OpenCASCADE (cascadio)."""

from __future__ import annotations

import io
from pathlib import Path

import trimesh

from .base import LoadOptions, ModelLoadError, read_bytes, to_mesh

SUFFIXES = frozenset({"step", "stp", "iges", "igs", "brep"})


def load(path: Path, options: LoadOptions) -> trimesh.Trimesh:
    try:
        import cascadio
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise ModelLoadError("CAD support needs the 'cascadio' package") from exc

    suffix = path.suffix.lower().lstrip(".")
    kind = "iges" if suffix in {"iges", "igs"} else "step"
    data = read_bytes(path, "could not read the CAD file")

    try:
        glb = cascadio.load(data, file_type=kind)
    except Exception as exc:  # noqa: BLE001 - OpenCASCADE raises many types
        raise ModelLoadError(f"could not convert the CAD file: {exc}") from exc

    try:
        scene = trimesh.load(io.BytesIO(glb), file_type="glb", force="scene", process=False)
    except Exception as exc:  # noqa: BLE001
        raise ModelLoadError(f"could not read the converted geometry: {exc}") from exc
    return to_mesh(scene)
