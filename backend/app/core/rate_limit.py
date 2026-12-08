"""轻量滑动窗口限流（2026-10-26 审计 I）。

为什么不用现成中间件：本项目没有引入 slowapi/redis 客户端，而简历上传是**唯一**
需要限流的重接口（一次 = 抽文本 + 一次 LLM，30–40s）。自己写 30 行就够，不引依赖。

口径与边界
----------
- **进程内**：多 worker 时每进程各限 N 次 → 实际上限是 N×worker 数。
  这仍然把"无限刷"变成"有界"，比没有强；真要全局精确，应换 Redis 计数器
  （`redis_url` 已在配置里，但当前代码没有任何地方接 Redis，不在本次范围）。
- **按用户限流**：登录用户的 `user_id` 作 key；未登录请求根本进不了接口（401）。
- **滑动窗口**：记录每次命中的时间戳，窗口外的自动淘汰 —— 不做固定窗口，
  否则"59 秒打满 10 次 + 60 秒再打 10 次"能瞬间打 20 次。
- **失败也计数**：坏文件、空文本同样消耗一次配额（刷接口本来靠"失败不花钱"）。
"""

from __future__ import annotations

import time
from collections import deque
from threading import Lock

from app.config import get_settings


class SlidingWindowLimiter:
    """`limit` 次 / `window_seconds` 秒的滑动窗口限流器。"""

    def __init__(self, limit: int, window_seconds: float, clock=time.monotonic) -> None:
        if limit <= 0:
            raise ValueError("limit 必须为正数")
        if window_seconds <= 0:
            raise ValueError("window_seconds 必须为正数")
        self.limit = limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._events: dict[str, deque[float]] = {}
        self._lock = Lock()

    def hit(self, key: str) -> tuple[bool, float]:
        """记一次命中；返回 `(是否放行, 需要等待的秒数)`。"""
        now = self._clock()
        with self._lock:
            window = self._events.setdefault(key, deque())
            cutoff = now - self.window_seconds
            while window and window[0] <= cutoff:
                window.popleft()
            if len(window) >= self.limit:
                retry_after = window[0] + self.window_seconds - now
                return False, max(retry_after, 0.0)
            window.append(now)
            self._prune()
            return True, 0.0

    def reset(self) -> None:
        """清空所有计数（测试用；生产不需要调用）。"""
        with self._lock:
            self._events.clear()

    def _prune(self) -> None:
        """key 太多时清掉空窗口，避免"每个用户一个 deque"长期堆积。"""
        if len(self._events) < 4096:
            return
        empty = [key for key, window in self._events.items() if not window]
        for key in empty:
            del self._events[key]


_upload_limiter: SlidingWindowLimiter | None = None
_upload_limiter_config: tuple[int, float] | None = None

#: 安全整改 F8：登录按「用户名」计数（5 次 / 15 分钟），注册按 IP（10 次 / 小时）。
#: 10 而非更严的 3：靶场/测试会在同一 IP 上连续注册多个账号；10 仍能挡住批量注册。
_login_limiter = SlidingWindowLimiter(5, 15 * 60)
_register_limiter = SlidingWindowLimiter(10, 60 * 60)


def check_login(key: str) -> float | None:
    allowed, retry = _login_limiter.hit(f"login:{key}")
    return None if allowed else retry


def check_register(key: str) -> float | None:
    allowed, retry = _register_limiter.hit(f"register:{key}")
    return None if allowed else retry


def reset_all_limiters() -> None:
    """测试夹具用：清空登录/注册/上传计数。"""
    _login_limiter.reset()
    _register_limiter.reset()
    if _upload_limiter is not None:
        _upload_limiter.reset()


def resume_upload_limiter() -> SlidingWindowLimiter:
    """按当前配置取上传限流器（配置改了自动重建）。"""
    global _upload_limiter, _upload_limiter_config
    settings = get_settings()
    config = (settings.resume_upload_rate_limit, settings.resume_upload_rate_window_seconds)
    if _upload_limiter is None or _upload_limiter_config != config:
        _upload_limiter = SlidingWindowLimiter(*config)
        _upload_limiter_config = config
    return _upload_limiter


def check_resume_upload(user_id: int) -> float | None:
    """放行返回 None；被限流返回需等待秒数。"""
    allowed, retry_after = resume_upload_limiter().hit(f"resume_upload:{user_id}")
    return None if allowed else retry_after


__all__ = [
    "SlidingWindowLimiter",
    "check_resume_upload",
    "resume_upload_limiter",
]
