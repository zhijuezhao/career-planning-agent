"""滑动窗口限流器的纯逻辑测试（审计 I，2026-10-26）。"""

from __future__ import annotations

import pytest
from app.core.rate_limit import SlidingWindowLimiter, resume_upload_limiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_allows_up_to_limit_then_blocks():
    clock = FakeClock()
    limiter = SlidingWindowLimiter(limit=2, window_seconds=60, clock=clock)

    assert limiter.hit("u1") == (True, 0.0)
    assert limiter.hit("u1") == (True, 0.0)
    allowed, retry_after = limiter.hit("u1")
    assert allowed is False
    assert retry_after == pytest.approx(60.0)


def test_keys_are_independent():
    clock = FakeClock()
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60, clock=clock)

    assert limiter.hit("u1")[0] is True
    assert limiter.hit("u1")[0] is False
    assert limiter.hit("u2")[0] is True  # 别人不受影响


def test_window_slides():
    """窗口外的命中被淘汰 —— 不是"每分钟清零"，而是真正滑动。"""
    clock = FakeClock()
    limiter = SlidingWindowLimiter(limit=2, window_seconds=60, clock=clock)

    limiter.hit("u1")
    clock.advance(30)
    limiter.hit("u1")
    assert limiter.hit("u1")[0] is False

    clock.advance(31)  # 第一次命中滑出窗口
    allowed, retry_after = limiter.hit("u1")
    assert allowed is True
    assert retry_after == 0.0


def test_retry_after_counts_down():
    clock = FakeClock()
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60, clock=clock)

    limiter.hit("u1")
    clock.advance(20)
    allowed, retry_after = limiter.hit("u1")
    assert allowed is False
    assert retry_after == pytest.approx(40.0)


def test_reset_clears_state():
    clock = FakeClock()
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60, clock=clock)

    limiter.hit("u1")
    assert limiter.hit("u1")[0] is False
    limiter.reset()
    assert limiter.hit("u1")[0] is True


def test_rejects_bad_config():
    with pytest.raises(ValueError):
        SlidingWindowLimiter(limit=0, window_seconds=60)
    with pytest.raises(ValueError):
        SlidingWindowLimiter(limit=1, window_seconds=0)


def test_limiter_follows_settings(monkeypatch):
    """配置改了要自动重建（否则改了 env 也不生效）。"""
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "resume_upload_rate_limit", 1)
    monkeypatch.setattr(settings, "resume_upload_rate_window_seconds", 30.0)
    limiter = resume_upload_limiter()
    assert limiter.limit == 1
    assert limiter.window_seconds == 30.0

    monkeypatch.setattr(settings, "resume_upload_rate_limit", 3)
    limiter2 = resume_upload_limiter()
    assert limiter2.limit == 3
