"""Tests for the abuse guards."""

from __future__ import annotations

from stlviewer.limits import RateLimiter, WorkQueue


def test_rate_limiter_blocks_a_second_request() -> None:
    limiter = RateLimiter(cooldown_seconds=10)

    assert limiter.allow(1, now=100.0) is True
    assert limiter.allow(1, now=105.0) is False
    assert limiter.allow(1, now=110.0) is True


def test_rate_limiter_is_per_user() -> None:
    limiter = RateLimiter(cooldown_seconds=10)

    assert limiter.allow(1, now=100.0) is True
    assert limiter.allow(2, now=100.0) is True


def test_rate_limiter_can_be_disabled() -> None:
    limiter = RateLimiter(cooldown_seconds=0)

    assert limiter.allow(1, now=100.0) is True
    assert limiter.allow(1, now=100.0) is True


def test_retry_after_counts_down() -> None:
    limiter = RateLimiter(cooldown_seconds=10)
    limiter.allow(1, now=100.0)

    assert limiter.retry_after(1, now=104.0) == 6.0
    assert limiter.retry_after(1, now=200.0) == 0.0
    assert limiter.retry_after(99, now=100.0) == 0.0


def test_work_queue_refuses_above_the_limit() -> None:
    queue = WorkQueue(limit=2)

    assert queue.try_acquire() is True
    assert queue.try_acquire() is True
    assert queue.try_acquire() is False
    assert queue.size == 2

    queue.release()
    assert queue.try_acquire() is True


def test_work_queue_never_goes_negative() -> None:
    queue = WorkQueue(limit=1)

    queue.release()
    assert queue.size == 0
