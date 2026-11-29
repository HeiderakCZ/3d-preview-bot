"""STL pipeline: read the binary layout directly with NumPy.

STL is the one format where a dedicated reader pays off: a binary file is just
a 80 byte header, a triangle count and 50 bytes per triangle. Parsing it with
``np.frombuffer`` avoids building half a million Python tuples first.
"""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import trimesh

from .base import LoadOptions, ModelLoadError, read_bytes

SUFFIXES = frozenset({"stl"})

HEADER = 84
RECORD = 50
# normal (3 float32) + three vertices (9 float32) + attribute byte count
RECORD_DTYPE = np.dtype(
    [("normal", "<f4", (3,)), ("vertices", "<f4", (3, 3)), ("attribute", "<u2")]
)
# Trailing slack some exporters add after the last triangle.
SLACK = 4096


def load(path: Path, options: LoadOptions) -> trimesh.Trimesh:
    data = read_bytes(path)
    if not data:
        raise ModelLoadError("the file is empty")

    count = _binary_count(data)
    if count is not None:
        return _from_binary(data, count, options)
    return _from_ascii(path)


def _binary_count(data: bytes) -> int | None:
    """Triangle count when the data is a binary STL, ``None`` for ASCII."""
    if len(data) < HEADER:
        return None
    count = struct.unpack_from("<I", data, 80)[0]
    expected = HEADER + RECORD * count
    if count == 0 or len(data) < expected or len(data) - expected > SLACK:
        return None
    return count


def _from_binary(data: bytes, count: int, options: LoadOptions) -> trimesh.Trimesh:
    if count > options.max_input_faces:
        raise ModelLoadError(
            f"the mesh has {count:,} triangles, more than this server renders "
            f"({options.max_input_faces:,})"
        )
    # A structured view reads the three vertices in place, with no intermediate
    # copy of the vertex soup.
    records = np.frombuffer(data, dtype=RECORD_DTYPE, count=count, offset=HEADER)
    vertices = records["vertices"].reshape(-1, 3).astype(np.float64)
    faces = np.arange(count * 3, dtype=np.int64).reshape(count, 3)
    # loaders._clean merges the vertices once, for every pipeline.
    return trimesh.Trimesh(vertices=vertices, faces=faces, process=False)


def _from_ascii(path: Path) -> trimesh.Trimesh:
    """ASCII files are rare and small, trimesh handles them well enough."""
    try:
        scene = trimesh.load(str(path), file_type="stl", force="scene", process=False)
    except Exception as exc:  # noqa: BLE001 - trimesh raises many types
        raise ModelLoadError(f"could not read the STL file: {exc}") from exc
    if isinstance(scene, trimesh.Scene):
        meshes = [g for g in scene.geometry.values() if len(getattr(g, "faces", [])) > 0]
        if not meshes:
            raise ModelLoadError("the file contains no triangles")
        return meshes[0]
    return scene
