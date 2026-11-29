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
        entries = []
        with contextlib.suppress(OSError), os.scandir(self.root) as scan:
            for item in scan:
                if item.is_file():
                    stat = item.stat()
                    entries.append((stat.st_mtime, stat.st_size, Path(item.path)))
        entries.sort()
        total = sum(size for _, size, _ in entries)
        target = int(self.max_bytes * 0.9)
        removed = 0
        for _, size, entry in entries:
            if total <= target:
                break
            try:
                entry.unlink()
                total -= size
                removed += 1
            except OSError:  # pragma: no cover - concurrent removal
                continue
        if removed:
            log.debug("cache pruned: removed %d files", removed)
