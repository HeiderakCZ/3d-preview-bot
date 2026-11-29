"""Generate synthetic 3MF files and compare the loaders.

    python scripts/bench_3mf.py --triangles 82000
    python scripts/bench_3mf.py --triangles 1000000 --engine both

``peak`` is the extra resident memory the load costs in this process; for the
authoritative number run each engine in a fresh process, which the script does
when ``--engine both`` is given.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HEADER = """<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="en-US"
  xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
 <resources><object id="1" type="model"><mesh><vertices>"""
MIDDLE = "</vertices><faces>"
FOOTER = """</faces></mesh></object></resources>
 <build><item objectid="1"/></build>
</model>"""


def write_3mf(path: Path, triangles: int) -> int:
    """A flat grid: (n-1)^2 quads, two triangles each."""
    side = max(2, int(round((triangles / 2) ** 0.5)) + 1)
    span = 100.0
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
            'package/2006/content-types"><Default Extension="model" ContentType='
            '"application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>',
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/'
            'package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>',
        )
        with archive.open("3D/3dmodel.model", "w") as handle:
            handle.write(HEADER.encode())
            step = span / (side - 1)
            buffer: list[str] = []
            for row in range(side):
                for column in range(side):
                    buffer.append(
                        f'<vertex x="{column * step:.4f}" y="{row * step:.4f}" z="0"/>'
                    )
                if len(buffer) > 20000:
                    handle.write("".join(buffer).encode())
                    buffer.clear()
            handle.write("".join(buffer).encode())
            buffer.clear()
            handle.write(MIDDLE.encode())
            count = 0
            for row in range(side - 1):
                for column in range(side - 1):
                    a = row * side + column
                    buffer.append(f'<triangle v1="{a}" v2="{a + 1}" v3="{a + side}"/>')
                    buffer.append(f'<triangle v1="{a + 1}" v2="{a + side + 1}" v3="{a + side}"/>')
                    count += 2
                    if len(buffer) > 20000:
                        handle.write("".join(buffer).encode())
                        buffer.clear()
            handle.write("".join(buffer).encode())
            handle.write(FOOTER.encode())
    return count


def peak_mb() -> float:
    try:
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    except ImportError:
        import psutil

        return psutil.Process().memory_info().rss / (1024 * 1024)


def measure(path: Path, engine: str) -> tuple[float, float, int]:
    import time

    import trimesh

    before = peak_mb()
    start = time.perf_counter()
    if engine == "pipeline":
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        from stlviewer.loaders import load_model

        mesh = load_model(path)
    else:
        scene = trimesh.load(str(path), force="scene", process=False)
        mesh = trimesh.util.concatenate([g for g in scene.geometry.values()])
    elapsed = time.perf_counter() - start
    return elapsed, peak_mb() - before, len(mesh.faces)


def run_child(path: Path, engine: str) -> str:
    code = (
        "import sys; sys.path.insert(0, r'{}');"
        "from scripts.bench_3mf import measure; from pathlib import Path;"
        "t, m, f = measure(Path(r'{}'), '{}');"
        "print('%.3f %.1f %d' % (t, m, f))"
    ).format(Path(__file__).resolve().parents[1] / "src", path, engine)
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    if result.returncode != 0:
        return "failed: " + result.stderr.strip().splitlines()[-1]
    return result.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--triangles", type=int, default=82_000)
    parser.add_argument("--engine", choices=["pipeline", "trimesh", "both"], default="pipeline")
    parser.add_argument("--keep", action="store_true", help="keep the generated file")
    args = parser.parse_args()

    target = Path(tempfile.mkdtemp(prefix="bench3mf-")) / "bench.3mf"
    triangles = write_3mf(target, args.triangles)
    size = target.stat().st_size / (1024 * 1024)
    print(f"generated {target}  {triangles:,} triangles, {size:.1f} MB\n")

    engines = ["pipeline", "trimesh"] if args.engine == "both" else [args.engine]
    print(f"{'engine':<10} {'time':>8} {'peak':>10}")
    for engine in engines:
        output = run_child(target, engine)
        if output.startswith("failed"):
            print(f"{engine:<10} {output}")
            continue
        elapsed, peak, faces = output.split()
        print(f"{engine:<10} {float(elapsed):>7.3f}s {float(peak):>8.1f} MB  ({int(faces):,} faces)")

    if not args.keep:
        target.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
