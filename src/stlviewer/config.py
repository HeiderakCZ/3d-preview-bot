"""Configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_EXTENSIONS = (
    "stl",
    "3mf",
    "step",
    "stp",
    "iges",
    "igs",
    "obj",
    "ply",
    "glb",
    "gltf",
    "off",
    "brep",
)


class ConfigError(RuntimeError):
    """Raised when the environment does not describe a usable configuration."""


def _text(name: str, default: str) -> str:
    value = os.environ.get(name, "").strip()
    return value or default


def _integer(name: str, default: int, minimum: int = 0) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}, got {value}")
    return value


def _number(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}, got {value}")
    return value


def _identifiers(name: str) -> tuple[int, ...]:
    raw = os.environ.get(name, "").replace(" ", "")
    if not raw:
        return ()
    try:
        return tuple(int(part) for part in raw.split(",") if part)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a comma separated list of server IDs") from exc


def _extensions(name: str) -> frozenset[str]:
    raw = os.environ.get(name, "").replace(" ", "")
    if not raw:
        return frozenset(DEFAULT_EXTENSIONS)
    values = {part.lower().lstrip(".") for part in raw.split(",") if part}
    return frozenset(values)


@dataclass(frozen=True)
class RenderSettings:
    """Everything the renderer needs, as plain picklable values."""

    size: int = 512
    frames: int = 32
    duration_ms: int = 52
    supersample: int = 2
    tilt_deg: float = 18.0
    background: str = "#1e1f22"
    model_colour: str = "#d7dce3"
    colours: int = 96

    def as_dict(self) -> dict[str, object]:
        return {
            "size": self.size,
            "frames": self.frames,
            "duration_ms": self.duration_ms,
            "supersample": self.supersample,
            "tilt_deg": self.tilt_deg,
            "background": self.background,
            "model_colour": self.model_colour,
            "colours": self.colours,
        }


@dataclass(frozen=True)
class Settings:
    token: str
    guild_ids: tuple[int, ...] = ()
    allowed_extensions: frozenset[str] = frozenset(DEFAULT_EXTENSIONS)
    max_file_mb: int = 10
    max_concurrent: int = 1
    max_queue: int = 20
    max_worker_mb: int = 1536
    max_input_faces: int = 4000000
    cooldown_seconds: int = 10
    max_uncompressed_mb: int = 256
    max_faces: int = 60000
    cache_dir: Path = Path("/data/cache")
    cache_max_mb: int = 2048
    log_level: str = "INFO"
    render: RenderSettings = field(default_factory=RenderSettings)

    @property
    def max_file_bytes(self) -> int:
        return self.max_file_mb * 1024 * 1024

    @property
    def cache_max_bytes(self) -> int:
        return self.cache_max_mb * 1024 * 1024

    def job_options(self) -> dict[str, object]:
        return {
            "max_faces": self.max_faces,
            "max_uncompressed_bytes": self.max_uncompressed_mb * 1024 * 1024,
            "max_input_faces": self.max_input_faces,
            "render": self.render.as_dict(),
        }

    @classmethod
    def from_env(cls) -> Settings:
        token = os.environ.get("DISCORD_TOKEN", "").strip()
        if not token:
            raise ConfigError(
                "DISCORD_TOKEN is not set. Put your bot token into .env "
                "(see .env.example) or export it in the environment."
            )
        render = RenderSettings(
            size=_integer("RENDER_SIZE", 512, 64),
            frames=_integer("RENDER_FRAMES", 32, 4),
            duration_ms=_integer("RENDER_FRAME_MS", 52, 10),
            supersample=_integer("RENDER_SUPERSAMPLE", 2, 1),
            tilt_deg=_number("RENDER_TILT", 18.0),
            background=_text("RENDER_BACKGROUND", "#1e1f22"),
            model_colour=_text("RENDER_MODEL_COLOUR", "#d7dce3"),
            colours=_integer("RENDER_COLOURS", 96, 8),
        )
        return cls(
            token=token,
            guild_ids=_identifiers("GUILD_IDS"),
            allowed_extensions=_extensions("ALLOWED_EXTENSIONS"),
            max_file_mb=_integer("MAX_FILE_MB", 10, 1),
            max_concurrent=_integer("MAX_CONCURRENT", 1, 1),
            max_queue=_integer("MAX_QUEUE", 20, 1),
            max_worker_mb=_integer("MAX_WORKER_MB", 1536, 0),
            max_input_faces=_integer("MAX_INPUT_FACES", 4_000_000, 1000),
            cooldown_seconds=_integer("COOLDOWN_SECONDS", 10, 0),
            max_uncompressed_mb=_integer("MAX_UNCOMPRESSED_MB", 256, 1),
            max_faces=_integer("MAX_FACES", 60000, 100),
            cache_dir=Path(_text("CACHE_DIR", "/data/cache")),
            cache_max_mb=_integer("CACHE_MAX_MB", 2048, 0),
            log_level=_text("LOG_LEVEL", "INFO").upper(),
            render=render,
        )
