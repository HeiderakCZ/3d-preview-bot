"""Turntable renderer: a triangle mesh becomes an animated GIF.

The renderer is a small software rasteriser built on NumPy and Pillow, so it
runs on any CPU-only machine: no GPU, no OpenGL, no X server, no system
libraries. That is what makes the Docker image portable.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .config import RenderSettings

log = logging.getLogger(__name__)

# Bump when the rendered output changes: it is part of the cache key, so old
# previews are regenerated instead of being served from the cache.
RENDERER_VERSION = "8"

# Light directions in camera space (x right, y towards the viewer, z up).
KEY_LIGHT = np.array([-0.42, 0.62, 0.66])
KEY_LIGHT = KEY_LIGHT / np.linalg.norm(KEY_LIGHT)
FILL_LIGHT = np.array([0.55, 0.30, -0.25])
FILL_LIGHT = FILL_LIGHT / np.linalg.norm(FILL_LIGHT)

# Fraction of the frame the model may fill.
FRAME_MARGIN = 0.94

# Triangles smaller than this many square pixels (at supersampled resolution)
# are skipped: they cost a Python call to PIL and cover nothing.
MIN_PIXEL_AREA = 0.15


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
    cull = _can_cull(points, triangles)

    images = [
        _draw_frame(frame * scale, triangles, options, canvas, base_colour, cull)
        for frame in rotated
    ]
    _save_gif(images, destination, options)
    return len(images)


def _can_cull(vertices: np.ndarray, faces: np.ndarray) -> bool:
    """True for a closed, consistently wound, outward facing mesh.

    Painter's algorithm interleaves the two sides of a thin wall: viewed at an
    angle they overlap on screen while their depths interleave. Dropping the
    faces that point away from the camera removes the problem entirely, but it
    is only safe when the surface is a proper closed shell.
    """
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    if len(edges) == 0:
        return False

    # Pack both endpoints into one int64 and sort 1-D: np.unique(axis=0) packs
    # rows into a void dtype and compares with memcmp, which is an order of
    # magnitude slower for a few hundred thousand edges.
    base = int(vertices.shape[0]) + 1
    start = edges[:, 0].astype(np.int64)
    end = edges[:, 1].astype(np.int64)
    _, directed_counts = np.unique(start * base + end, return_counts=True)
    low = np.minimum(start, end)
    high = np.maximum(start, end)
    _, undirected_counts = np.unique(low * base + high, return_counts=True)

    # A handful of defects is fine (booleans and STEP tessellation leave a few);
    # a real open surface has boundary edges everywhere.
    tolerance = max(4, int(len(undirected_counts) * 0.001))
    if int((undirected_counts == 1).sum()) > tolerance:
        return False  # open surface, e.g. a sheet or a broken STL
    if int((directed_counts > 1).sum()) > tolerance:
        return False  # inconsistent winding: culling would punch holes

    # Inverted winding would cull every face and the model would vanish.
    corners = vertices[faces]
    volume = np.einsum(
        "ij,ij->i", corners[:, 0], np.cross(corners[:, 1], corners[:, 2])
    ).sum()
    return float(volume) > 0.0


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
    cull: bool = False,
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

    if cull:
        # The camera looks along -Y, so only faces with a +Y normal are visible.
        facing = normals[:, 1] > 0.0
        if not np.any(facing):
            return image
        triangles = triangles[facing]
        normals = normals[facing]
        facing = np.ones(len(triangles), dtype=bool)
    else:
        # Two passes: back facing polygons first, then the ones facing the
        # camera. Within a pass the usual far-to-near order applies. Drawing
        # the two sides of a thin wall in separate passes is what stops the
        # back face from painting stripes over the front one.
        facing = normals[:, 1] > 0.0
        normals[~facing] *= -1.0  # two sided lighting

    screen_x = (triangles[:, :, 0] * 0.5 + 0.5) * pixels
    screen_y = (0.5 - triangles[:, :, 2] * 0.5) * pixels

    # Each triangle costs one Python call to PIL, so drop the ones that cover
    # less than a pixel: they are invisible but not free.
    area = 0.5 * np.abs(
        (screen_x[:, 1] - screen_x[:, 0]) * (screen_y[:, 2] - screen_y[:, 0])
        - (screen_x[:, 2] - screen_x[:, 0]) * (screen_y[:, 1] - screen_y[:, 0])
    )
    keep = area >= MIN_PIXEL_AREA
    if not np.all(keep):
        triangles = triangles[keep]
        normals = normals[keep]
        screen_x = screen_x[keep]
        screen_y = screen_y[keep]
        facing = facing[keep]
        if not len(triangles):
            return image

    lambert = np.clip(normals @ KEY_LIGHT, 0.0, None)
    bounce = np.clip(normals @ FILL_LIGHT, 0.0, None)
    shade = np.clip(0.24 + 0.78 * lambert + 0.15 * bounce, 0.0, 1.0)

    colours = np.clip(base_colour[None, :] * shade[:, None], 0.0, 255.0).astype(np.uint8)

    depth = triangles[:, :, 1].mean(axis=1)
    if cull:
        groups = [np.argsort(depth)]
    else:
        back = np.flatnonzero(~facing)
        front = np.flatnonzero(facing)
        groups = [back[np.argsort(depth[back])], front[np.argsort(depth[front])]]

    # Gather everything once, in draw order, so the loop only does one zip
    # instead of two list lookups and a tuple allocation per triangle.
    order = np.concatenate(groups) if len(groups) > 1 else groups[0]
    coordinates = np.stack((screen_x[order], screen_y[order]), axis=2).reshape(len(order), 6)
    packed = (
        (colours[order, 0].astype(np.uint32) << 16)
        | (colours[order, 1].astype(np.uint32) << 8)
        | colours[order, 2].astype(np.uint32)
    )

    draw = ImageDraw.Draw(image)
    coordinate_rows = coordinates.tolist()
    fill_rows = packed.tolist()
    # When supersampling, the downscale already blends the hairline seams
    # between adjacent triangles, and stroking every polygon costs ~15%.
    stroke = options.supersample == 1
    for polygon, fill in zip(coordinate_rows, fill_rows, strict=True):
        if stroke:
            draw.polygon(polygon, fill=fill, outline=fill)
        else:
            draw.polygon(polygon, fill=fill)

    if options.supersample > 1:
        # BOX is an exact block average for a 2:1 reduction: the same
        # antialiasing as LANCZOS at a third of the cost.
        return image.resize((options.size, options.size), Image.BOX)
    return image


def _save_gif(images: list[Image.Image], destination: Path, options: RenderSettings) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    # One palette for every frame keeps the animation from flickering.
    reference = images[0].quantize(colors=options.colours, method=Image.Quantize.MEDIANCUT)
    # Error diffusion is a serial loop over every pixel and costs ~7x a plain
    # palette lookup. With 256 colours the difference is invisible; a noise
    # dither was tried and doubled the file size, so plain lookup wins.
    frames = [frame.quantize(palette=reference, dither=Image.Dither.NONE) for frame in images]
    frames[0].save(
        destination,
        save_all=True,
        append_images=frames[1:],
        duration=options.duration_ms,
        loop=0,
        optimize=False,
        disposal=2,
    )


@lru_cache(maxsize=8)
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
