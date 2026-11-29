"""One render, start to finish, in a worker process.

The function is deliberately a plain module level callable with picklable
arguments so it can be handed to a ``ProcessPoolExecutor``.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from .config import RenderSettings
from .loaders import load_model
from .mesh_ops import prepare_mesh
from .render import render_gif

log = logging.getLogger(__name__)


def render_model(source: str, destination: str, options: dict) -> dict:
    """Load ``source``, render it to ``destination`` and return statistics."""
    path = Path(source)
    render_settings = RenderSettings(**options["render"])

    mesh = load_model(
        path,
        max_uncompressed_bytes=int(options.get("max_uncompressed_bytes", 256 * 1024 * 1024)),
        max_input_faces=int(options.get("max_input_faces", 4_000_000)),
    )
    mesh, info = prepare_mesh(mesh, int(options["max_faces"]))

    render_gif(
        np.asarray(mesh.vertices, dtype=np.float64),
        np.asarray(mesh.faces, dtype=np.int64),
        Path(destination),
        render_settings,
    )

    stats = info.as_dict()
    stats["format"] = path.suffix.lstrip(".").upper()
    log.debug("rendered %s: %s", path.name, stats)
    return stats
