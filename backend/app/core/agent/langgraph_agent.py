from __future__ import annotations

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.graph import StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import RetryPolicy

from app.config import Settings, get_settings
from app.core.agent.resilience import (
    RETRYABLE_EXCEPTIONS,
    build_retry_policy,
    resolve_timeout,
)
from app.core.agent.strategies import (
    GRAPH_NODE_CALL_MODEL,
    GRAPH_NODE_EXECUTE_TOOLS,
    AgentStrategy,
    resolve,
)

# 兼容再导出：`GRAPH_NODE_*` / `build_retry_policy` / `RETRYABLE_EXCEPTIONS` 历史上都
# 从本模块 import（测试与注释里引用过），#12 拆进子模块后这里继续对外提供。
__all__ = [
    "GRAPH_NODE_CALL_MODEL",
    "GRAPH_NODE_EXECUTE_TOOLS",
    "RETRYABLE_EXCEPTIONS",
    "build_agent",
    "build_agent_graph",
    "build_retry_policy",
    "compile_agent",
    "resolve_timeout",
    "resolve_strategy",
]


def resolve_strategy(settings: Settings | None = None) -> AgentStrategy:
    """按配置取推理策略（``AGENT_STRATEGY``，默认 ``react``）。

    未知策略名直接抛 —— 静默回退会让"配置没生效"变成查不出来的幽灵问题。
    """
    s = settings or get_settings()
    return resolve(s.agent_strategy)


def build_agent_graph(
    llm: BaseChatModel,
    tools: list[BaseTool] | None = None,
    *,
    retry_policy: RetryPolicy | None = None,
    timeout: float | None = None,
    strategy: AgentStrategy | None = None,
) -> StateGraph:
    """Build the agent loop graph **by strategy**（#12 起是薄壳）。

    默认策略是 ``react``（两节点 ``agent ↔ tools``），行为与 #12 之前**逐字一致**。
    调用方（`chat.py`）不需要知道具体是哪种策略 —— 只认 ``compile_agent``。

    节点韧性（#11）由策略自己挂：
        - **只有 ``agent`` 节点**带 ``retry_policy``（LLM 调用幂等，重放安全）；
        - ``tools`` 节点**不带**：`generate_career_report` 会写 `report_records` +
          落 Word 文件，重试 = 重复记录 + 重复文件；
        - ``timeout`` 默认 ``None``（不设超时）。

    Args:
        llm: LLM with tools already bound via ``.bind_tools()``.
        tools: 保留参数（历史签名）；``tools_by_name`` 是调用时经
            ``config["configurable"]`` 传入的，本函数不负责建那张表。
        retry_policy: 显式指定重试策略；不给则按配置构造。
        timeout: 显式指定 agent 节点超时秒数；不给则读配置。
        strategy: 显式指定策略；不给则按配置解析。

    Returns:
        An un-compiled ``StateGraph(AgentState)``.
    """
    chosen = strategy if strategy is not None else resolve_strategy()
    return chosen.build_graph(llm, tools, retry_policy=retry_policy, timeout=timeout)


def compile_agent(
    llm: BaseChatModel,
    tools: list[BaseTool] | None = None,
    *,
    retry_policy: RetryPolicy | None = None,
    timeout: float | None = None,
    strategy: AgentStrategy | None = None,
) -> CompiledStateGraph:
    """Build and compile the agent graph（按策略）。

    Invoke with config to pass the LLM and tools:
        compiled.ainvoke(initial_state, {"configurable": {"llm": llm, "tools_by_name": tools_by_name}})

    Returns:
        A compiled ``CompiledStateGraph``.
    """
    return build_agent_graph(
        llm, tools, retry_policy=retry_policy, timeout=timeout, strategy=strategy
    ).compile()


def build_agent(
    llm: BaseChatModel,
    tools: list[BaseTool] | None = None,
    *,
    retry_policy: RetryPolicy | None = None,
    timeout: float | None = None,
    strategy: AgentStrategy | None = None,
) -> CompiledStateGraph:
    """Alias for ``compile_agent``."""
    return compile_agent(
        llm, tools, retry_policy=retry_policy, timeout=timeout, strategy=strategy
    )
