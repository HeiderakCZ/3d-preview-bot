"""Configuration tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from stlviewer.config import ConfigError, Settings


def test_requires_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    with pytest.raises(ConfigError, match="DISCORD_TOKEN"):
        Settings.from_env()


def test_defaults_are_sane(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    settings = Settings.from_env()

    assert settings.max_file_mb == 10
    assert "stl" in settings.allowed_extensions
    assert "step" in settings.allowed_extensions
    assert settings.render.size == 512
    assert settings.max_file_bytes == 10 * 1024 * 1024
    assert settings.max_queue == 20
    assert settings.cooldown_seconds == 10


def test_values_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.setenv("GUILD_IDS", " 111, 222 ")
    monkeypatch.setenv("ALLOWED_EXTENSIONS", ".STL, 3mf")
    monkeypatch.setenv("MAX_FILE_MB", "5")
    monkeypatch.setenv("RENDER_SIZE", "320")
    monkeypatch.setenv("CACHE_DIR", "/tmp/cache")

    settings = Settings.from_env()

    assert settings.guild_ids == (111, 222)
    assert settings.allowed_extensions == frozenset({"stl", "3mf"})
    assert settings.max_file_mb == 5
    assert settings.render.size == 320
    assert settings.cache_dir == Path("/tmp/cache")


def test_invalid_numbers_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.setenv("MAX_CONCURRENT", "many")
    with pytest.raises(ConfigError, match="MAX_CONCURRENT"):
        Settings.from_env()
