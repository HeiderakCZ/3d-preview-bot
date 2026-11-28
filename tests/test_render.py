"""Renderer tests: the GIF is valid, animated and frames actually differ."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import trimesh
from PIL import Image, ImageChops

from stlviewer.config import RenderSettings
from stlviewer.render import render_gif


@pytest.fixture()
def bracket() -> trimesh.Trimesh:
    base = trimesh.creation.box(extents=(60.0, 30.0, 8.0))
    peg = trimesh.creation.cylinder(radius=5.0, height=26.0, sections=32)
    peg.apply_translation((18.0, 0.0, 15.0))
    return trimesh.util.concatenate([base, peg])


def test_renders_animated_gif(tmp_path: Path, bracket: trimesh.Trimesh) -> None:
    target = tmp_path / "preview.gif"
    options = RenderSettings(size=96, frames=4, supersample=1)

    frames = render_gif(bracket.vertices, bracket.faces, target, options)

    assert frames == 4
    assert target.is_file()
    with Image.open(target) as image:
        assert image.format == "GIF"
        assert image.n_frames == 4
        assert image.size == (96, 96)


def test_rotation_changes_the_picture(tmp_path: Path, bracket: trimesh.Trimesh) -> None:
    target = tmp_path / "spin.gif"
    render_gif(
        bracket.vertices,
        bracket.faces,
        target,
        RenderSettings(size=96, frames=4, supersample=1),
    )

    with Image.open(target) as image:
        image.seek(0)
        first = image.convert("RGB").copy()
        image.seek(1)
        second = image.convert("RGB").copy()

    assert ImageChops.difference(first, second).getbbox() is not None


def test_model_is_centred_and_fully_visible(tmp_path: Path, bracket: trimesh.Trimesh) -> None:
    target = tmp_path / "frame.gif"
    render_gif(
        bracket.vertices,
        bracket.faces,
        target,
        RenderSettings(size=128, frames=1, supersample=1, background="#000000"),
    )

    with Image.open(target) as image:
        pixels = np.asarray(image.convert("RGB"))
    lit = pixels.sum(axis=2) > 20
    assert lit.any(), "nothing was drawn"
    # Nothing may touch the border: the model has to fit the frame.
    assert not lit[0, :].any() and not lit[-1, :].any()
    assert not lit[:, 0].any() and not lit[:, -1].any()


def test_rejects_empty_geometry(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        render_gif(np.zeros((0, 3)), np.zeros((0, 3), dtype=int), tmp_path / "x.gif")
