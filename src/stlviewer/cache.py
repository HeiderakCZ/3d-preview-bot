"""A tiny on-disk cache so the same file is only rendered once."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
from pathlib import Path

log = logging.getLogger(__name__)


class Cache:
    """Stores rendered previews keyed by the SHA-256 of the source file."""

    def __init__(self, root: Path, max_bytes: int) -> None:
        self.root = Path(root)
        self.max_bytes = max(int(max_bytes), 0)
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, key: str, suffix: str = ".gif") -> Path:
        return self.root / f"{key}{suffix}"

    def get(self, key: str, suffix: str = ".gif") -> Path | None:
        path = self.path_for(key, suffix)
        if not path.is_file():
            return None
        # keep recently used files alive during pruning
        with contextlib.suppress(OSError):
            os.utime(path, None)
        return path

    def put(self, key: str, source: Path, suffix: str = ".gif", meta: dict | None = None) -> Path:
        destination = self.path_for(key, suffix)
        temporary = destination.with_suffix(destination.suffix + ".part")
        shutil.copyfile(source, temporary)
        os.replace(temporary, destination)
        if meta is not None:
            self.path_for(key, ".json").write_text(json.dumps(meta), encoding="utf-8")
        self.prune()
        return destination

    def meta(self, key: str) -> dict | None:
        path = self.path_for(key, ".json")
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def prune(self) -> None:
        """Drop the least recently used entries until the cache fits its budget."""
        if self.max_bytes <= 0:
            return
        entries = sorted(
            (entry for entry in self.root.iterdir() if entry.is_file()),
            key=lambda entry: entry.stat().st_mtime,
        )
        total = sum(entry.stat().st_size for entry in entries)
        target = int(self.max_bytes * 0.9)
        removed = 0
        for entry in entries:
            if total <= target:
                break
            try:
                size = entry.stat().st_size
                entry.unlink()
                total -= size
                removed += 1
            except OSError:  # pragma: no cover - concurrent removal
                continue
        if removed:
            log.debug("cache pruned: removed %d files", removed)
