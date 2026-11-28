"""Render a model to a GIF from the command line.

Handy for checking that a file renders before dropping it into Discord, and
for tuning the look without restarting the bot::

    stlviewer-render part.step -o part.gif --size 640 --frames 48
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import RenderSettings
from .jobs import render_model
from .loaders import ModelLoadError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stlviewer-render",
        description="Render a 3D model file to an animated turntable GIF.",
    )
    parser.add_argument("input", type=Path, help="STL, 3MF, STEP, IGES, OBJ, PLY, GLB, GLTF")
    parser.add_argument("-o", "--output", type=Path, help="output GIF (default: <input>.gif)")
    parser.add_argument("--size", type=int, default=512, help="frame size in pixels (default: 512)")
    parser.add_argument("--frames", type=int, default=32, help="number of frames (default: 32)")
    parser.add_argument("--max-faces", type=int, default=20000, help="triangle budget (default: 20000)")
    parser.add_argument("--background", default="#1e1f22", help="background colour (default: #1e1f22)")
    parser.add_argument("--colour", default="#d7dce3", help="model colour (default: #d7dce3)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.input.is_file():
        print(f"error: {args.input} does not exist", file=sys.stderr)
        return 1

    output = args.output or args.input.with_suffix(".gif")
    options = {
        "max_faces": args.max_faces,
        "render": RenderSettings(
            size=args.size,
            frames=args.frames,
            background=args.background,
            model_colour=args.colour,
        ).as_dict(),
    }

    try:
        stats = render_model(str(args.input), str(output), options)
    except ModelLoadError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    size_kb = output.stat().st_size / 1024
    print(f"{output}  ({size_kb:.0f} kB)")
    print(
        "  {format}: {faces:,} triangles, rendered {rendered_faces:,}, "
        "{extents[0]:.1f} x {extents[1]:.1f} x {extents[2]:.1f} mm".format(**stats)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
