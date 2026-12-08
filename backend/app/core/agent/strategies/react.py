"""ReAct 策略 —— **现有两节点图的逐字搬迁**（#12，2026-10-22）。

    agent ──(有 tool_calls)──▶ tools ──▶ agent ──▶ … ──▶ END

零行为变化是这一版唯一目标：

* 节点函数仍是 `nodes.call_model` / `nodes.execute_tools` / `nodes.should_continue`；
* 节点名仍是 ``agent`` / ``tools``；
* **只有 agent 节点带重试**（tools 会写库/落文件，重试 = 重复产出）；
* 默认不设超时（理由见 `app/core/agent/resilience.py`）。
"""

from __future__ import annotations

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.graph import END, StateGraph
from langgraph.types import RetryPolicy

from app.core.agent.nodes import AgentState, call_model, execute_tools, should_continue
from app.core.agent.resilience import build_retry_policy, resolve_timeout
from app.core.agent.strategies.base import (
    GRAPH_NODE_CALL_MODEL,
    GRAPH_NODE_EXECUTE_TOOLS,
    AgentStrategy,
)


class ReActStrategy(AgentStrategy):
    """标准 ReAct 循环（agent ↔ tools），本项目的默认策略。"""

    name = "react"

    def build_graph(
        self,
        llm: BaseChatModel,
        tools: list[BaseTool] | None = None,
        *,
        retry_policy: RetryPolicy | None = None,
        timeout: float | None = None,
    ) -> StateGraph:
        policy = retry_policy if retry_policy is not None else build_retry_policy()
        node_timeout = resolve_timeout(timeout=timeout)

        graph = StateGraph(AgentState)

        graph.add_node(
            GRAPH_NODE_CALL_MODEL,
            call_model,
            retry_policy=policy,
            timeout=node_timeout,
        )
        graph.add_node(GRAPH_NODE_EXECUTE_TOOLS, execute_tools)

        graph.set_entry_point(GRAPH_NODE_CALL_MODEL)
        graph.add_conditional_edges(
            GRAPH_NODE_CALL_MODEL,
            should_continue,
            {"tools": GRAPH_NODE_EXECUTE_TOOLS, "end": END},
        )
        graph.add_edge(GRAPH_NODE_EXECUTE_TOOLS, GRAPH_NODE_CALL_MODEL)

        return graph


__all__ = ["ReActStrategy"]
