"""Cache tests."""

from __future__ import annotations

import os
import time
from pathlib import Path

from stlviewer.cache import Cache


def test_put_and_get(tmp_path: Path) -> None:
    cache = Cache(tmp_path, max_bytes=1024 * 1024)
    source = tmp_path / "source.gif"
    source.write_bytes(b"gif-bytes")

    stored = cache.put("abc123", source, meta={"faces": 12})

    assert stored.is_file()
    assert stored.read_bytes() == b"gif-bytes"
    assert cache.get("abc123") == stored
    assert cache.meta("abc123") == {"faces": 12}


def test_missing_entry_returns_none(tmp_path: Path) -> None:
    cache = Cache(tmp_path, max_bytes=1024 * 1024)
    assert cache.get("nope") is None
    assert cache.meta("nope") is None


def test_prune_drops_the_oldest_entries(tmp_path: Path) -> None:
    cache = Cache(tmp_path, max_bytes=300)

    for index, size in enumerate((200, 200, 200)):
        source = tmp_path / f"source{index}.gif"
        source.write_bytes(b"x" * size)
        cache.put(f"key{index}", source)
        # make the ordering explicit instead of relying on clock resolution
        stamp = time.time() - (10 - index)
        os.utime(cache.path_for(f"key{index}"), (stamp, stamp))

    cache.prune()

    remaining = [path for path in tmp_path.glob("key*.gif")]
    assert len(remaining) <= 2
    assert cache.get("key0") is None
