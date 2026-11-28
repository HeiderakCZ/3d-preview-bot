"""Loader tests: every supported container format round-trips."""

from __future__ import annotations

from pathlib import Path

import pytest
import trimesh

from stlviewer.loaders import ModelLoadError, load_model


@pytest.fixture(scope="module")
def sample_mesh() -> trimesh.Trimesh:
    body = trimesh.creation.box(extents=(40.0, 20.0, 10.0))
    boss = trimesh.creation.cylinder(radius=6.0, height=18.0, sections=32)
    boss.apply_translation((10.0, 0.0, 10.0))
    return trimesh.util.concatenate([body, boss])


@pytest.mark.parametrize("suffix", ["stl", "obj", "ply", "glb", "off"])
def test_mesh_formats_load(tmp_path: Path, sample_mesh: trimesh.Trimesh, suffix: str) -> None:
    target = tmp_path / f"part.{suffix}"
    sample_mesh.export(target)

    mesh = load_model(target)

    assert len(mesh.faces) > 0
    assert len(mesh.vertices) > 0
    # The loader merges the per-face vertex soup that STL/OBJ arrive as.
    assert len(mesh.vertices) < len(mesh.faces) * 3


def test_unknown_extension_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("hello")
    with pytest.raises(ModelLoadError, match="not a supported"):
        load_model(path)


def test_empty_file_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "empty.stl"
    path.write_bytes(b"")
    with pytest.raises(ModelLoadError):
        load_model(path)
