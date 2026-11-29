"""Mesh preparation tests: decimation keeps the shape and the budget."""

from __future__ import annotations

import numpy as np
import trimesh

from stlviewer.mesh_ops import prepare_mesh


def dense_sphere() -> trimesh.Trimesh:
    sphere = trimesh.creation.icosphere(subdivisions=4)
    sphere.apply_scale(20.0)
    return sphere


def test_dense_mesh_is_decimated() -> None:
    mesh = dense_sphere()
    assert len(mesh.faces) > 4000

    reduced, info = prepare_mesh(mesh, max_faces=1000)

    assert len(reduced.faces) <= 1000
    assert info.faces == len(mesh.faces)
    assert info.rendered_faces == len(reduced.faces)


def test_decimation_keeps_dimensions() -> None:
    mesh = dense_sphere()
    reduced, info = prepare_mesh(mesh, max_faces=1500)

    for before, after in zip(mesh.extents, reduced.extents, strict=True):
        assert abs(before - after) / before < 0.05
    assert info.extents[0] == float(reduced.extents[0])


def test_small_mesh_is_left_alone() -> None:
    mesh = trimesh.creation.box(extents=(1.0, 2.0, 3.0))
    reduced, info = prepare_mesh(mesh, max_faces=20000)

    assert len(reduced.faces) == len(mesh.faces)
    assert info.rendered_faces == info.faces
    assert np.allclose(info.extents, (1.0, 2.0, 3.0))


def thin_walled_part() -> trimesh.Trimesh:
    """A 3 mm wall shell, the shape quadric decimation likes to collapse."""
    outer = trimesh.creation.box(extents=(60.0, 40.0, 80.0))
    inner = trimesh.creation.box(extents=(54.0, 34.0, 74.0))
    inner.invert()
    shell = trimesh.util.concatenate([outer, inner])
    return shell.subdivide().subdivide().subdivide()


def test_thin_walls_survive_decimation() -> None:
    mesh = thin_walled_part()
    before = float(mesh.volume)

    reduced, _ = prepare_mesh(mesh, max_faces=1500)

    assert len(reduced.faces) < len(mesh.faces)
    # A collapsed wall keeps most of its area but loses the enclosed volume,
    # which is what made previews look "see through".
    assert float(reduced.volume) / before > 0.85
