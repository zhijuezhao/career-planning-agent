"""策略注册表（学 Dify ``AgentStrategyResolver``）—— #12，2026-10-22。

调用方只认名字：

    strategy = resolve(settings.agent_strategy)
    graph = strategy.build_graph(llm, tools)

策略名来源：``settings.agent_strategy``（默认 ``react``）。写错名字**直接抛**
（列出可选值）—— 静默回退会让"配置没生效"变成一个查不出来的幽灵问题。
"""

from __future__ import annotations

from app.core.agent.strategies.base import (
    GRAPH_NODE_CALL_MODEL,
    GRAPH_NODE_EXECUTE_TOOLS,
    AgentStrategy,
)
from app.core.agent.strategies.react import ReActStrategy

#: 策略名 → 单例（策略本身无状态，复用即可）
STRATEGY_REGISTRY: dict[str, AgentStrategy] = {
    ReActStrategy.name: ReActStrategy(),
}

#: 默认策略名（与 `Settings.agent_strategy` 的默认值保持一致）
DEFAULT_STRATEGY = ReActStrategy.name


def available_strategies() -> list[str]:
    """已注册的策略名（排序后返回，便于稳定展示/断言）。"""
    return sorted(STRATEGY_REGISTRY)


def resolve(name: str | None) -> AgentStrategy:
    """按名字取策略。

    - ``None`` / 空串 → 默认策略（配置缺失不该让聊天挂掉）；
    - 大小写不敏感；
    - 未知名字 → ``ValueError``（**不静默回退**）。
    """
    key = (name or "").strip().lower() or DEFAULT_STRATEGY
    strategy = STRATEGY_REGISTRY.get(key)
    if strategy is None:
        raise ValueError(
            f"未知的 Agent 策略：{name!r}（可选：{available_strategies()}）"
        )
    return strategy


__all__ = [
    "DEFAULT_STRATEGY",
    "GRAPH_NODE_CALL_MODEL",
    "GRAPH_NODE_EXECUTE_TOOLS",
    "STRATEGY_REGISTRY",
    "AgentStrategy",
    "available_strategies",
    "resolve",
]
