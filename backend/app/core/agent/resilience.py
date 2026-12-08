"""Agent 节点韧性：可重试异常清单与重试策略构造 —— #11（2026-10-22）。

## 为什么单独一个模块

`langgraph_agent` 要按配置建图，`strategies/react` 也要用同一套重试策略。
两边都放进 `langgraph_agent` 会形成循环 import（strategy ← agent ← strategy）。
这里只放"与图结构无关的韧性策略"，两边都可以安全依赖。

## 只重试"重放安全"的失败

- 内置 `TimeoutError` / `ConnectionError` / `OSError`：网络层直抛；
- **openai SDK 的异常必须显式列出**：`langchain-openai` 底层是 openai SDK，
  它把超时与连接失败包成 `openai.APITimeoutError`（⊂ `APIConnectionError`），
  这些类**不继承**内置 `ConnectionError` —— 只写内置类型等于重试永远空转。

`ValueError` / `KeyError` 这类**代码或请求错误**绝不能重试：重放只会再错一次，白烧钱。
"""

from __future__ import annotations

from langgraph.types import RetryPolicy

from app.config import Settings, get_settings

#: 值得重试的异常（重放安全）
RETRYABLE_EXCEPTIONS: tuple[type[BaseException], ...] = (
    TimeoutError,  # asyncio / httpx 直抛（Python 3.11+ 与 asyncio.TimeoutError 同类）
    ConnectionError,
    OSError,  # 含网络中断、DNS 失败等
)

try:  # pragma: no cover - 依赖是否可导入不是本模块的契约
    import openai

    RETRYABLE_EXCEPTIONS += (
        openai.APIConnectionError,  # 含 APITimeoutError（其子类）
        openai.RateLimitError,  # 429
        openai.InternalServerError,  # 5xx
    )
except ImportError:  # pragma: no cover
    pass


def build_retry_policy(settings: Settings | None = None) -> RetryPolicy:
    """按配置构造 agent 节点的重试策略。

    `max_attempts` **含首次**：3 = 首次 + 重试 2 次；`max_attempts <= 1` 即关闭重试。

    注意 `RetryPolicy` 是 NamedTuple，字段名是 `initial_interval`（**不是** `delay`）——
    汇总表里 `RetryPolicy(..., delay=1.0)` 的写法会直接 `TypeError`。
    """
    s = settings or get_settings()
    return RetryPolicy(
        max_attempts=max(1, int(s.agent_retry_max_attempts)),
        initial_interval=max(0.0, float(s.agent_retry_initial_interval)),
        retry_on=RETRYABLE_EXCEPTIONS,
    )


def resolve_timeout(settings: Settings | None = None, timeout: float | None = None) -> float | None:
    """节点超时：显式值优先；否则读配置，**0/负数一律视为"不设超时"**。

    为什么默认不设：deepseek 的长回答 + 工具链可能超过 30s，本项目已踩过
    "前端 30s 超时 < 后端同步解析 35–40s" 的坑（git f46a47f）。
    """
    s = settings or get_settings()
    value = s.agent_call_model_timeout if timeout is None else timeout
    return value if value and value > 0 else None


__all__ = ["RETRYABLE_EXCEPTIONS", "build_retry_policy", "resolve_timeout"]
