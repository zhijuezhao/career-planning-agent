"""推理策略接口（#12，2026-10-22）。

学 Dify 的 ``AgentStrategy``：**策略 = 一种"怎么想"的图结构**，接口固定，
实现可插拔。这样以后加 Plan-Execute / CoT 不用动调用方
（`chat.py` 只认 `compile_agent`）。

## 刻意只搬 ReAct

本轮**只**把现有的两节点 ReAct 图原样搬进 `react.py`，**不写 PlanExecute**：
没有真实需求支撑的策略就是没验证过的代码，写进去只会增加维护面。

## 节点名常量

``agent`` / ``tools`` 这两个名字是**对外契约的一部分**（测试直接断言
`graph.nodes` 的键、`astream_events` 的 `metadata.langgraph_node` 也依赖它），
所以放在 base 里，由 `langgraph_agent` 再导出。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.graph import StateGraph
from langgraph.types import RetryPolicy

#: 调模型的节点名（对外契约，别改）
GRAPH_NODE_CALL_MODEL = "agent"

#: 执行工具的节点名（对外契约，别改）
GRAPH_NODE_EXECUTE_TOOLS = "tools"


class AgentStrategy(ABC):
    """一种推理策略：把 ``state`` 字典变成一张 LangGraph 图。"""

    #: 策略名（配置里用它选策略）
    name: str = ""

    @abstractmethod
    def build_graph(
        self,
        llm: BaseChatModel,
        tools: list[BaseTool] | None = None,
        *,
        retry_policy: RetryPolicy | None = None,
        timeout: float | None = None,
    ) -> StateGraph:
        """构造（**未编译**的）``StateGraph``。

        Args:
            llm: 已 ``bind_tools`` 的模型。
            tools: 保留参数（历史签名）。``tools_by_name`` 是调用时经
                ``config["configurable"]`` 传入的，这里不负责建表。
            retry_policy: agent 节点的重试策略（None → 由实现自行决定）。
            timeout: agent 节点超时秒数（None → 不设超时）。
        """

    def __repr__(self) -> str:  # pragma: no cover - 调试便利
        return f"<{type(self).__name__} name={self.name!r}>"


__all__ = [
    "GRAPH_NODE_CALL_MODEL",
    "GRAPH_NODE_EXECUTE_TOOLS",
    "AgentStrategy",
]
