"""推理策略注册表与切换（#12，2026-10-22）。

这组用例要守住三件事：

1. **默认路径零行为变化**：`AGENT_STRATEGY` 未配置时图结构与 #12 之前一致
   （节点名、边、agent 节点的重试、tools 节点**没有**重试）；
2. 策略可插拔：注册表能查到、能解析、大小写不敏感；
3. **写错策略名直接抛**，不静默回退（否则配置没生效会变成查不出来的幽灵问题）。
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from app.config import Settings
from app.core.agent.langgraph_agent import (
    build_agent_graph,
    compile_agent,
    resolve_strategy,
)
from app.core.agent.strategies import (
    DEFAULT_STRATEGY,
    STRATEGY_REGISTRY,
    available_strategies,
    resolve,
)
from app.core.agent.strategies.base import (
    GRAPH_NODE_CALL_MODEL,
    GRAPH_NODE_EXECUTE_TOOLS,
    AgentStrategy,
)
from app.core.agent.strategies.react import ReActStrategy
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import RetryPolicy


class TestRegistry:
    def test_react_is_registered_and_is_default(self):
        assert "react" in available_strategies()
        assert DEFAULT_STRATEGY == "react"
        assert isinstance(STRATEGY_REGISTRY["react"], ReActStrategy)

    def test_resolve_is_case_insensitive(self):
        assert resolve("ReAct").name == "react"
        assert resolve("  REACT  ").name == "react"

    @pytest.mark.parametrize("value", [None, ""])
    def test_missing_name_falls_back_to_default(self, value):
        """配置缺失不该让聊天挂掉 → 回退默认策略（与"写错名字"区别对待）。"""
        assert resolve(value).name == DEFAULT_STRATEGY

    def test_unknown_name_raises_with_available_list(self):
        with pytest.raises(ValueError) as exc:
            resolve("plan_execute")  # 本轮刻意没实现
        assert "plan_execute" in str(exc.value)
        assert "react" in str(exc.value)

    def test_strategy_interface_requires_build_graph(self):
        class _Bad(AgentStrategy):
            name = "bad"

        with pytest.raises(TypeError):
            _Bad()  # 抽象方法未实现


class TestDefaultPathUnchanged:
    def test_graph_structure_matches_pre_refactor(self):
        graph = build_agent_graph(MagicMock())

        assert set(graph.nodes.keys()) == {GRAPH_NODE_CALL_MODEL, GRAPH_NODE_EXECUTE_TOOLS}
        assert graph.nodes[GRAPH_NODE_CALL_MODEL].retry_policy is not None
        assert graph.nodes[GRAPH_NODE_CALL_MODEL].retry_policy.max_attempts == 3
        # 红线：tools 节点不许有重试（会写库/落文件）
        assert graph.nodes[GRAPH_NODE_EXECUTE_TOOLS].retry_policy is None
        assert graph.nodes[GRAPH_NODE_CALL_MODEL].timeout is None

    def test_compile_agent_still_returns_compiled_graph(self):
        assert isinstance(compile_agent(MagicMock()), CompiledStateGraph)

    @pytest.mark.asyncio
    async def test_end_to_end_invoke_still_works(self):
        """搬完图之后真跑一遍（不是只看结构）。"""
        llm = MagicMock()
        llm.ainvoke = MagicMock(return_value=AIMessage(content="回答", tool_calls=[]))

        async def _ainvoke(*args, **kwargs):
            return AIMessage(content="回答", tool_calls=[])

        llm.ainvoke = _ainvoke
        compiled = compile_agent(llm)

        result = await compiled.ainvoke(
            {"messages": [HumanMessage(content="你好")]},
            {"configurable": {"llm": llm, "tools_by_name": {}}},
        )
        assert result["messages"][-1].content == "回答"

    def test_explicit_strategy_argument_is_honored(self):
        strategy = ReActStrategy()
        graph = build_agent_graph(MagicMock(), strategy=strategy)
        assert set(graph.nodes.keys()) == {GRAPH_NODE_CALL_MODEL, GRAPH_NODE_EXECUTE_TOOLS}

    def test_explicit_retry_policy_and_timeout_are_honored(self):
        policy = RetryPolicy(max_attempts=2, initial_interval=0.0, jitter=False)
        graph = build_agent_graph(MagicMock(), retry_policy=policy, timeout=90.0)
        assert graph.nodes[GRAPH_NODE_CALL_MODEL].retry_policy.max_attempts == 2
        node_timeout = graph.nodes[GRAPH_NODE_CALL_MODEL].timeout
        assert getattr(node_timeout, "run_timeout", node_timeout) == 90.0


class TestSettingIsHonored:
    def test_resolve_strategy_reads_setting(self, monkeypatch):
        assert resolve_strategy(Settings(agent_strategy="react")).name == "react"

    def test_bad_setting_raises_loudly(self):
        with pytest.raises(ValueError):
            resolve_strategy(Settings(agent_strategy="does-not-exist"))

    def test_settings_default_is_react(self):
        assert Settings().agent_strategy == "react"
