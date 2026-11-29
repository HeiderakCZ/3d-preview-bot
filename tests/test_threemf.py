"""3MF fast path vs. lxml fallback: same answers, robust to chunking."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from stlviewer.loaders import ModelLoadError, load_model
from stlviewer.pipelines import threemf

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

VERTICES = """<vertex x="0" y="0" z="0"/>
<vertex x="10" y="0" z="0"/>
<vertex x="0" y="10" z="0"/>
<vertex x="10" y="10" z="0"/>"""
FACES = """<triangle v1="0" v2="1" v3="2"/><triangle v1="1" v2="3" v3="2"/>"""


def model(resources: str, build: str, unit: str = "millimeter") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="{unit}" xml:lang="en-US"
  xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
  xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">
  <resources>{resources}</resources>
  <build>{build}</build>
</model>"""


def write_package(path: Path, parts: dict[str, str], root: str = "3D/3dmodel.model") -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("_rels/.rels", RELATIONSHIPS.format(target=root))
        for name, content in parts.items():
            archive.writestr(name, content)
    return path


def simple_package(path: Path, **kwargs) -> Path:
    resources = (
        f'<object id="1" type="model"><mesh><vertices>{VERTICES}</vertices>'
        f"<faces>{FACES}</faces></mesh></object>"
    )
    return write_package(path, {"3D/3dmodel.model": model(resources, '<item objectid="1"/>')}, **kwargs)


@pytest.fixture()
def package(tmp_path: Path) -> Path:
    return simple_package(tmp_path / "simple.3mf")


def describe(mesh) -> tuple:
    return (len(mesh.faces), tuple(mesh.extents.round(4)), round(float(mesh.area), 4))


def test_canonical_file_takes_the_fast_path(package: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lxml fallback is ~3x slower, so a plain file must never touch it."""

    def boom(*args, **kwargs):
        raise AssertionError("the slow fallback ran on a canonical file")

    monkeypatch.setattr(threemf._FallbackParser, "__init__", boom)

    mesh = load_model(package)

    assert len(mesh.faces) == 2


def test_fast_path_reads_the_mesh(package: Path) -> None:
    mesh = load_model(package)
    assert describe(mesh) == (2, (10.0, 10.0, 0.0), 100.0)


def test_fallback_gives_the_same_mesh(package: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fast = describe(load_model(package))

    monkeypatch.setattr(threemf, "FORCE_FALLBACK", True)
    slow = describe(load_model(package))

    assert fast == slow


@pytest.mark.parametrize("chunk", [1, 7, 64, 4096])
def test_chunk_boundaries_do_not_matter(
    package: Path, monkeypatch: pytest.MonkeyPatch, chunk: int
) -> None:
    expected = describe(load_model(package))

    monkeypatch.setattr(threemf, "CHUNK", chunk)

    assert describe(load_model(package)) == expected


def test_production_extension_reads_other_parts(tmp_path: Path) -> None:
    other = model(
        f'<object id="7" type="model"><mesh><vertices>{VERTICES}</vertices>'
        f"<faces>{FACES}</faces></mesh></object>",
        "<build/>",
    )
    root = model(
        '<object id="1" type="model"><components>'
        '<component objectid="7" p:path="/3D/Objects/other.model"'
        ' transform="1 0 0 0 1 0 0 0 1 100 0 0"/></components></object>',
        '<item objectid="1"/>',
    )
    target = write_package(
        tmp_path / "production.3mf",
        {"3D/3dmodel.model": root, "3D/Objects/other.model": other},
    )

    mesh = load_model(target)

    assert len(mesh.faces) == 2
    assert mesh.bounds[0][0] == pytest.approx(100.0)
    assert mesh.bounds[1][0] == pytest.approx(110.0)


def test_out_of_range_indices_are_reported(tmp_path: Path) -> None:
    resources = (
        f'<object id="1" type="model"><mesh><vertices>{VERTICES}</vertices>'
        '<faces><triangle v1="0" v2="1" v3="99"/></faces></mesh></object>'
    )
    target = write_package(
        tmp_path / "broken.3mf", {"3D/3dmodel.model": model(resources, '<item objectid="1"/>')}
    )

    with pytest.raises(ModelLoadError, match="do not exist"):
        load_model(target)


def test_truncated_model_falls_back_and_reports(tmp_path: Path) -> None:
    target = write_package(
        tmp_path / "truncated.3mf",
        {"3D/3dmodel.model": '<model><resources><object id="1"><mesh><vertices><vertex x="0'},
    )

    with pytest.raises(ModelLoadError):
        load_model(target)


def test_zip_bomb_is_rejected_while_streaming(tmp_path: Path) -> None:
    target = simple_package(tmp_path / "bomb.3mf")

    with pytest.raises(ModelLoadError, match="expands to more than"):
        load_model(target, max_uncompressed_bytes=200)


def test_resource_limits_are_enforced(tmp_path: Path) -> None:
    resources = (
        f'<object id="1" type="model"><mesh><vertices>{VERTICES}</vertices>'
        f"<faces>{FACES}</faces></mesh></object>"
    )
    target = write_package(
        tmp_path / "dense.3mf", {"3D/3dmodel.model": model(resources, '<item objectid="1"/>')}
    )

    with pytest.raises(ModelLoadError):
        load_model(target, max_input_faces=1)
