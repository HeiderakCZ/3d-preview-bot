"""Pipeline tests: each format family takes its own route."""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import numpy as np
import pytest
import trimesh

from stlviewer.loaders import PIPELINES, SUPPORTED_EXTENSIONS, ModelLoadError, load_model

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>"""

RELATIONSHIPS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/{target}" Id="rel0"
    Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>"""


def write_3mf(path: Path, model: str, target: str = "3D/3dmodel.model") -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("_rels/.rels", RELATIONSHIPS.format(target=target))
        archive.writestr(target, model)
    return path


def model_xml(resources: str, build: str, unit: str = "millimeter") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="{unit}" xml:lang="en-US"
  xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <resources>{resources}</resources>
  <build>{build}</build>
</model>"""


UNIT_TRIANGLE = """<vertex x="0" y="0" z="0"/>
<vertex x="10" y="0" z="0"/>
<vertex x="0" y="20" z="0"/>"""
UNIT_FACE = """<triangle v1="0" v2="1" v3="2"/>"""


def test_registry_covers_every_supported_extension() -> None:
    assert frozenset(PIPELINES) == SUPPORTED_EXTENSIONS
    assert {"stl", "3mf", "step", "obj"} <= SUPPORTED_EXTENSIONS


def test_3mf_roundtrip(tmp_path: Path) -> None:
    source = trimesh.creation.box(extents=(20.0, 30.0, 40.0))
    target = tmp_path / "box.3mf"
    source.export(target)

    mesh = load_model(target)

    assert len(mesh.faces) == 12
    assert np.allclose(mesh.extents, (20.0, 30.0, 40.0))
    assert float(mesh.volume) == pytest.approx(24000.0, rel=0.01)


def test_3mf_applies_build_transform(tmp_path: Path) -> None:
    target = write_3mf(
        tmp_path / "moved.3mf",
        model_xml(
            f'<object id="1" type="model"><mesh><vertices>{UNIT_TRIANGLE}</vertices>'
            f"<faces>{UNIT_FACE}</faces></mesh></object>",
            '<item objectid="1" transform="1 0 0 0 1 0 0 0 1 100 5 -3"/>',
        ),
    )

    mesh = load_model(target)

    centre = mesh.bounds.mean(axis=0)
    assert np.allclose(centre, (105.0, 15.0, -3.0), atol=1e-3)


def test_3mf_respects_units(tmp_path: Path) -> None:
    target = write_3mf(
        tmp_path / "inch.3mf",
        model_xml(
            f'<object id="1" type="model"><mesh><vertices>{UNIT_TRIANGLE}</vertices>'
            f"<faces>{UNIT_FACE}</faces></mesh></object>",
            '<item objectid="1"/>',
            unit="inch",
        ),
    )

    mesh = load_model(target)

    assert np.allclose(mesh.extents, (10 * 25.4, 20 * 25.4, 0.0), atol=1e-3)


def test_3mf_resolves_components(tmp_path: Path) -> None:
    target = write_3mf(
        tmp_path / "component.3mf",
        model_xml(
            f'<object id="2" type="model"><mesh><vertices>{UNIT_TRIANGLE}</vertices>'
            f"<faces>{UNIT_FACE}</faces></mesh></object>"
            '<object id="1" type="model"><components>'
            '<component objectid="2" transform="1 0 0 0 1 0 0 0 1 50 0 0"/>'
            "</components></object>",
            '<item objectid="1"/>',
        ),
    )

    mesh = load_model(target)

    assert len(mesh.faces) == 1
    assert mesh.bounds[1][0] == pytest.approx(60.0)


def test_3mf_rejects_a_broken_package(tmp_path: Path) -> None:
    path = tmp_path / "broken.3mf"
    path.write_bytes(b"this is not a zip")
    with pytest.raises(ModelLoadError, match="archive"):
        load_model(path)


def test_3mf_rejects_a_package_without_a_model(tmp_path: Path) -> None:
    path = tmp_path / "empty.3mf"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
    with pytest.raises(ModelLoadError, match="no 3D model part"):
        load_model(path)


def test_stl_binary_has_the_right_geometry(tmp_path: Path) -> None:
    source = trimesh.creation.box(extents=(5.0, 6.0, 7.0))
    target = tmp_path / "box.stl"
    source.export(target)

    mesh = load_model(target)

    assert len(mesh.faces) == 12
    assert np.allclose(mesh.extents, (5.0, 6.0, 7.0), atol=1e-4)


def test_stl_ascii_is_read(tmp_path: Path) -> None:
    target = tmp_path / "ascii.stl"
    target.write_text(
        "solid tri\n"
        " facet normal 0 0 1\n"
        "  outer loop\n"
        "   vertex 0 0 0\n"
        "   vertex 10 0 0\n"
        "   vertex 0 10 0\n"
        "  endloop\n"
        " endfacet\n"
        "endsolid tri\n"
    )

    mesh = load_model(target)

    assert len(mesh.faces) == 1
    assert mesh.area == pytest.approx(50.0)


def test_stl_rejects_an_absurd_triangle_count(tmp_path: Path) -> None:
    count = 10
    header = b"\x00" * 80 + struct.pack("<I", count)
    target = tmp_path / "dense.stl"
    target.write_bytes(header + b"\x00" * (50 * count))

    with pytest.raises(ModelLoadError, match="more than this server renders"):
        load_model(target, max_input_faces=5)
