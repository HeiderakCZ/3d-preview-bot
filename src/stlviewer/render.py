"""Turntable renderer: a triangle mesh becomes an animated GIF.

The renderer is a small software rasteriser built on NumPy and Pillow, so it
runs on any CPU-only machine: no GPU, no OpenGL, no X server, no system
libraries. That is what makes the Docker image portable.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .config import RenderSettings

log = logging.getLogger(__name__)

# Light directions in camera space (x right, y towards the viewer, z up).
KEY_LIGHT = np.array([-0.42, 0.62, 0.66])
FILL_LIGHT = np.array([0.55, 0.30, -0.25])

# Fraction of the frame the model may fill.
FRAME_MARGIN = 0.94


def render_gif(
    vertices: np.ndarray,
    faces: np.ndarray,
    destination: Path,
    options: RenderSettings | None = None,
) -> int:
    """Render a 360 degree turntable and write it as an animated GIF.

    Returns the number of frames written.
    """
    options = options or RenderSettings()
    points = np.asarray(vertices, dtype=np.float64)
    triangles = np.asarray(faces, dtype=np.int64)
    if points.ndim != 2 or points.shape[1] != 3 or len(points) < 3:
        raise ValueError("mesh has no usable vertices")
    if triangles.ndim != 2 or triangles.shape[1] != 3 or len(triangles) == 0:
        raise ValueError("mesh has no usable faces")

    points = points - (points.max(axis=0) + points.min(axis=0)) / 2.0
    frames = max(int(options.frames), 1)
    angles = np.arange(frames) * (360.0 / frames)

    rotated = np.stack([points @ _rotation(angle, options.tilt_deg).T for angle in angles])
    projected = rotated[:, :, [0, 2]]
    radius = float(np.linalg.norm(projected, axis=2).max())
    if not np.isfinite(radius) or radius <= 0.0:
        raise ValueError("mesh has no extent")
    scale = FRAME_MARGIN / radius

    background = _hex_to_rgb(options.background)
    base_colour = np.array(_hex_to_rgb(options.model_colour), dtype=np.float64)
    canvas = _gradient(options.size * options.supersample, background)

    images = [
        _draw_frame(frame * scale, triangles, options, canvas, base_colour) for frame in rotated
    ]
    _save_gif(images, destination, options)
    return len(images)


def _rotation(azimuth_deg: float, tilt_deg: float) -> np.ndarray:
    """Spin around the vertical axis, then tilt the model towards the camera."""
    a = np.radians(azimuth_deg)
    t = np.radians(tilt_deg)
    ca, sa = np.cos(a), np.sin(a)
    ct, st = np.cos(t), np.sin(t)
    spin = np.array([[ca, -sa, 0.0], [sa, ca, 0.0], [0.0, 0.0, 1.0]])
    tilt = np.array([[1.0, 0.0, 0.0], [0.0, ct, st], [0.0, -st, ct]])
    return tilt @ spin


def _draw_frame(
    points: np.ndarray,
    faces: np.ndarray,
    options: RenderSettings,
    canvas: Image.Image,
    base_colour: np.ndarray,
) -> Image.Image:
    pixels = options.size * options.supersample
    image = canvas.copy()

    triangles = points[faces]
    normals = np.cross(
        triangles[:, 1] - triangles[:, 0],
        triangles[:, 2] - triangles[:, 0],
    )
    lengths = np.linalg.norm(normals, axis=1)
    usable = lengths > 1e-12
    if not np.any(usable):
        return image
    triangles = triangles[usable]
    normals = normals[usable] / lengths[usable, None]

    # Two sided lighting: flip normals that point away from the camera so a
    # mesh with inconsistent winding still shades correctly.
    flipped = normals[:, 1] < 0.0
    normals[flipped] *= -1.0

    lambert = np.clip(normals @ (KEY_LIGHT / np.linalg.norm(KEY_LIGHT)), 0.0, None)
    bounce = np.clip(normals @ (FILL_LIGHT / np.linalg.norm(FILL_LIGHT)), 0.0, None)
    shade = np.clip(0.24 + 0.78 * lambert + 0.15 * bounce, 0.0, 1.0)

    depth = triangles[:, :, 1].mean(axis=1)
    span = float(depth.max() - depth.min())
    # A gentle depth cue only: a strong gradient shows up as banding
    # across large flat faces.
    fade = np.ones_like(depth)
    if span > 0.0:
        fade = 0.92 + 0.08 * (depth - depth.min()) / span

    colours = np.clip(base_colour[None, :] * (shade * fade)[:, None], 0.0, 255.0).astype(np.uint8)

    screen_x = (triangles[:, :, 0] * 0.5 + 0.5) * pixels
    screen_y = (0.5 - triangles[:, :, 2] * 0.5) * pixels
    coordinates = np.stack((screen_x, screen_y), axis=2).reshape(len(triangles), 6)

    draw = ImageDraw.Draw(image)
    coordinate_rows = coordinates.tolist()
    colour_rows = colours.tolist()
    # Painter's algorithm: far faces first. Outline in the fill colour closes
    # the hairline seams that appear between adjacent triangles.
    for index in np.argsort(depth).tolist():
        polygon = coordinate_rows[index]
        colour = tuple(colour_rows[index])
        draw.polygon(polygon, fill=colour, outline=colour)

    if options.supersample > 1:
        return image.resize((options.size, options.size), Image.LANCZOS)
    return image


def _save_gif(images: list[Image.Image], destination: Path, options: RenderSettings) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    # One palette for every frame keeps the animation from flickering.
    reference = images[0].quantize(colors=options.colours, method=Image.Quantize.MEDIANCUT)
    frames = [
        frame.quantize(palette=reference, dither=Image.Dither.FLOYDSTEINBERG) for frame in images
    ]
    frames[0].save(
        destination,
        save_all=True,
        append_images=frames[1:],
        duration=options.duration_ms,
        loop=0,
        optimize=True,
        disposal=2,
    )


def _gradient(size: int, rgb: tuple[int, int, int]) -> Image.Image:
    top = np.clip(np.array(rgb, dtype=np.float64) * 1.10, 0.0, 255.0)
    bottom = np.clip(np.array(rgb, dtype=np.float64) * 0.78, 0.0, 255.0)
    ramp = np.linspace(0.0, 1.0, size)[:, None]
    column = top[None, :] * (1.0 - ramp) + bottom[None, :] * ramp
    pixels = np.repeat(column[:, None, :], size, axis=1).astype(np.uint8)
    return Image.fromarray(pixels, "RGB")


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    text = value.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        raise ValueError(f"invalid colour {value!r}")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
