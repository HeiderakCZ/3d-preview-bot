"""Limits applied inside render worker processes."""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def limit_worker_memory(limit_mb: int) -> None:
    """Cap the address space of a worker so a huge model raises instead of
    being killed by the kernel.

    An OOM kill takes the whole process down and poisons the process pool,
    which is why a single oversized file used to break every later preview.
    With a limit in place the allocation fails with ``MemoryError`` and the
    bot can answer normally.
    """
    if limit_mb <= 0:
        return
    try:
        import resource
    except ImportError:  # Windows: no rlimits
        return

    limit = int(limit_mb) * 1024 * 1024
    try:
        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        if hard != resource.RLIM_INFINITY:
            limit = min(limit, hard)
        resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
    except (ValueError, OSError) as exc:  # pragma: no cover - platform specific
        log.warning("could not set the worker memory limit: %s", exc)
