"""Small bot helpers that do not need a live Discord connection."""

from __future__ import annotations

import asyncio

from stlviewer.bot import _safe_stem, _typing, _truncate


class _Manager:
    def __init__(self) -> None:
        self.entered = 0
        self.exited = 0

    async def __aenter__(self):
        self.entered += 1
        return self

    async def __aexit__(self, *exc_info):
        self.exited += 1
        return False


class _Channel:
    def __init__(self) -> None:
        self.manager = _Manager()

    def typing(self) -> _Manager:
        return self.manager


def test_typing_indicator_is_held_for_the_block() -> None:
    channel = _Channel()

    async def run() -> None:
        async with _typing(channel):
            assert channel.manager.entered == 1
        assert channel.manager.exited == 1

    asyncio.run(run())


def test_typing_is_a_noop_on_a_channel_without_support() -> None:
    async def run() -> None:
        async with _typing(object()):
            pass

    asyncio.run(run())


def test_typing_survives_a_failing_channel() -> None:
    class Broken:
        def typing(self):
            raise RuntimeError("no permission")

    async def run() -> None:
        async with _typing(Broken()):
            pass

    # Must not raise: a missing typing indicator cannot break a preview.
    asyncio.run(run())


def test_filenames_are_made_safe() -> None:
    assert _safe_stem("../../etc/passwd.stl") == "passwd"
    assert _safe_stem("naïve part (final).3MF") == "na_ve_part_final"
    assert _safe_stem("...") == "model"


def test_long_titles_are_truncated() -> None:
    assert len(_truncate("x" * 300, 50)) == 50
    assert _truncate("short", 50) == "short"
