"""Small guards that keep a public Discord server from exhausting the bot."""

from __future__ import annotations

import time


class RateLimiter:
    """Allows one request per user per cooldown window."""

    def __init__(self, cooldown_seconds: float, max_users: int = 4096) -> None:
        self.cooldown = float(cooldown_seconds)
        self.max_users = int(max_users)
        self._last: dict[int, float] = {}

    def allow(self, user_id: int, now: float | None = None) -> bool:
        """Return True when the user may act now, and record the attempt."""
        if self.cooldown <= 0:
            return True
        moment = time.monotonic() if now is None else now
        previous = self._last.get(user_id)
        if previous is not None and moment - previous < self.cooldown:
            return False
        self._last[user_id] = moment
        self._prune(moment)
        return True

    def retry_after(self, user_id: int, now: float | None = None) -> float:
        """Seconds the user still has to wait (0 when allowed right now)."""
        if self.cooldown <= 0:
            return 0.0
        moment = time.monotonic() if now is None else now
        previous = self._last.get(user_id)
        if previous is None:
            return 0.0
        return max(0.0, self.cooldown - (moment - previous))

    def _prune(self, moment: float) -> None:
        if len(self._last) <= self.max_users:
            return
        cutoff = moment - self.cooldown * 4
        self._last = {user: seen for user, seen in self._last.items() if seen >= cutoff}
        if len(self._last) > self.max_users:
            self._last.clear()


class WorkQueue:
    """Counts queued plus running jobs and refuses anything above the limit.

    Bound the queue, not just the workers: without it anyone can open hundreds
    of tasks that each hold a downloaded file in memory.
    """

    def __init__(self, limit: int) -> None:
        self.limit = max(int(limit), 1)
        self._active = 0

    @property
    def size(self) -> int:
        return self._active

    def try_acquire(self) -> bool:
        if self._active >= self.limit:
            return False
        self._active += 1
        return True

    def release(self) -> None:
        self._active = max(0, self._active - 1)
