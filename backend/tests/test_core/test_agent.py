from unittest.mock import AsyncMock, MagicMock

import pytest
from app.config import Settings
from app.core.agent.langgraph_agent import build_agent_graph, build_retry_policy, compile_agent
from app.core.agent.nodes import AgentState, call_model, execute_tools, should_continue
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, tool
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import RetryPolicy

# ── nodes.py tests ─────────────────────────────────────────────────────────


class MockLLM:
    """Minimal mock that mimics BaseChatModel.ainvoke."""

    def __init__(self, tool_calls: list | None = None, usage_metadata: dict | None = None):
        self._tool_calls = tool_calls or []
        self._usage_metadata = usage_metadata

    async def ainvoke(self, messages, **kwargs):
        return AIMessage(
            content="模型回复",
            tool_calls=self._tool_calls,
            usage_metadata=self._usage_metadata,
        )


class TestNodes:
    @pytest.mark.asyncio
    async def test_call_model_no_tool_calls(self):
        state: AgentState = {"messages": [HumanMessage(content="你好")]}
        llm = MockLLM(tool_calls=[])

        result = await call_model(state, config={"configurable": {"llm": llm}})

        assert len(result["messages"]) == 1
        assert result["messages"][0].content == "模型回复"
        assert result["next"] == "end"

    @pytest.mark.asyncio
    async def test_call_model_with_tool_calls(self):
        state: AgentState = {"messages": [HumanMessage(content="查天气")]}
        fake_tool_call = {"name": "weather", "args": {"city": "北京"}, "id": "call_1"}
        llm = MockLLM(tool_calls=[fake_tool_call])

        result = await call_model(state, config={"configurable": {"llm": llm}})

        assert result["next"] == "tools"

    @pytest.mark.asyncio
    async def test_execute_tools(self):
        mock_tool = AsyncMock(spec=BaseTool)
        mock_tool.name = "weather"
        mock_tool.ainvoke.return_value = "北京今天25°C"

        state: AgentState = {
            "messages": [
                AIMessage(
                    content="我来查天气",
                    tool_calls=[{"name": "weather", "args": {"city": "北京"}, "id": "call_1"}],
                )
            ]
        }

        result = await execute_tools(
            state, config={"configurable": {"tools_by_name": {"weather": mock_tool}}}
        )

        assert len(result["messages"]) == 1
        assert isinstance(result["messages"][0], ToolMessage)
        assert result["messages"][0].content == "北京今天25°C"
        assert result["messages"][0].tool_call_id == "call_1"
        assert result["next"] == "continue"

    @pytest.mark.asyncio
    async def test_execute_tools_tool_not_found(self):
        state: AgentState = {
            "messages": [
                AIMessage(
                    content="调用未知工具",
                    tool_calls=[{"name": "unknown_tool", "args": {}, "id": "call_2"}],
                )
            ]
        }

        result = await execute_tools(state, config={"configurable": {"tools_by_name": {}}})

        assert "not found" in result["messages"][0].content

    @pytest.mark.asyncio
    async def test_execute_tools_injects_runtime_identity(self):
        """运行时身份注入：`user_id` / `profile_id` 模型不可能知道，必须由 configurable 补齐。

        `profile_id` 与 `user_id` 是 **1:1 约定**（`snapshot_service` 里就写 `profile_id=user_id`）
        → 不注入的话 `generate_career_report(user_id, profile_id, ...)` 一调就报错。
        用真实 `@tool` 而不是 Mock：顺带验证 pydantic v2 的 `args_schema.model_fields` 读取路径。
        """

        @tool
        async def _fake_report(
            user_id: int, profile_id: int, target_job: str | None = None
        ) -> str:
            """Fake report tool for injection test."""
            return f"{user_id}|{profile_id}|{target_job}"

        state: AgentState = {
            "messages": [
                AIMessage(
                    content="生成报告",
                    tool_calls=[
                        {
                            "name": "_fake_report",
                            "args": {"target_job": "前端开发"},
                            "id": "call_3",
                        }
                    ],
                )
            ]
        }

        result = await execute_tools(
            state,
            config={
                "configurable": {
                    "tools_by_name": {"_fake_report": _fake_report},
                    "user_id": 42,
                }
            },
        )

        # user_id 与 profile_id 都被注入；模型自己给的 target_job 不被覆盖
        assert result["messages"][0].content == "42|42|前端开发"

    @pytest.mark.asyncio
    async def test_call_model_without_llm_raises_clear_error(self):
        """config 没带 llm 时给**明确**错误（此前是 AttributeError: 'NoneType' ...）。"""
        with pytest.raises(ValueError) as exc:
            await call_model(
                {"messages": [HumanMessage(content="你好")]}, config={"configurable": {}}
            )
        assert "configurable" in str(exc.value)

    def test_should_continue_returns_continue(self):
        assert should_continue({"next": "continue"}) == "continue"

    def test_should_continue_returns_end(self):
        assert should_continue({"next": "end"}) == "end"

    def test_should_continue_defaults_to_end(self):
        assert should_continue({}) == "end"


# ── langgraph_agent.py tests ────────────────────────────────────────────────


class TestLangGraphAgent:
    def test_build_agent_graph_structure(self):
        mock_llm = MagicMock()
        graph = build_agent_graph(mock_llm)

        node_names = set(graph.nodes.keys())
        assert "agent" in node_names
        assert "tools" in node_names

    def test_compile_agent_returns_compiled_graph(self):
        mock_llm = MagicMock()
        compiled = compile_agent(mock_llm)

        assert isinstance(compiled, CompiledStateGraph)

    @pytest.mark.asyncio
    async def test_agent_graph_simple_invoke(self):
        """Integration test: mock LLM without tool calls → should end immediately."""

        mock_llm = AsyncMock()
        mock_llm.ainvoke.return_value = AIMessage(content="最终回答", tool_calls=[])
        compiled = compile_agent(mock_llm)

        result = await compiled.ainvoke(
            {"messages": [HumanMessage(content="你好")]},
            {"configurable": {"llm": mock_llm, "tools_by_name": {}}},
        )

        assert len(result["messages"]) >= 2  # HumanMessage + AIMessage
        assert result["messages"][-1].content == "最终回答"


# ── #11 节点韧性（2026-10-22）────────────────────────────────────────────────


class FlakyLLM:
    """前 ``fail_times`` 次调用抛 ``exc``，之后正常返回。"""

    def __init__(self, exc: BaseException, fail_times: int = 1, answer: str = "重试成功"):
        self._exc = exc
        self._fail_times = fail_times
        self._answer = answer
        self.calls = 0

    async def ainvoke(self, messages, **kwargs):
        self.calls += 1
        if self.calls <= self._fail_times:
            raise self._exc
        return AIMessage(content=self._answer, tool_calls=[])


def _fast_policy(max_attempts: int = 2):
    """重试策略（不等待）：测试里不能真的睡 1 秒。"""
    return RetryPolicy(
        max_attempts=max_attempts,
        initial_interval=0.0,
        backoff_factor=1.0,
        jitter=False,
        retry_on=(TimeoutError,),
    )


class TestRetryPolicyConfig:
    def test_defaults_come_from_settings(self):
        policy = build_retry_policy()
        assert policy.max_attempts == 3  # 首次 + 重试 2 次
        assert policy.initial_interval == 1.0

    def test_max_attempts_is_clamped_to_one(self):
        """``max_attempts=0`` 会让 LangGraph 语义变得含糊 → 至少 1（= 不重试）。"""
        policy = build_retry_policy(Settings(agent_retry_max_attempts=0))
        assert policy.max_attempts == 1

    def test_negative_interval_is_clamped_to_zero(self):
        policy = build_retry_policy(Settings(agent_retry_initial_interval=-5))
        assert policy.initial_interval == 0.0

    def test_retryable_exceptions_cover_sdk_errors(self):
        """只列内置 ``TimeoutError`` 是**不够的**：openai SDK 的异常不继承它们。"""
        assert TimeoutError in build_retry_policy().retry_on

        import openai

        retry_on = build_retry_policy().retry_on
        assert openai.APIConnectionError in retry_on
        assert openai.RateLimitError in retry_on

    def test_programming_errors_are_not_retryable(self):
        retry_on = build_retry_policy().retry_on
        assert ValueError not in retry_on
        assert KeyError not in retry_on


class TestNodeResilienceWiring:
    def test_agent_node_carries_retry_policy(self):
        graph = build_agent_graph(MagicMock())
        assert graph.nodes["agent"].retry_policy is not None
        assert graph.nodes["agent"].retry_policy.max_attempts == 3

    def test_tools_node_has_no_retry_policy(self):
        """**红线**：工具会写库/落文件（如 generate_career_report），重试 = 重复产出。"""
        graph = build_agent_graph(MagicMock())
        assert graph.nodes["tools"].retry_policy is None

    def test_timeout_is_disabled_by_default(self):
        graph = build_agent_graph(MagicMock())
        assert graph.nodes["agent"].timeout is None

    def test_explicit_timeout_and_policy_are_honored(self):
        graph = build_agent_graph(MagicMock(), retry_policy=_fast_policy(), timeout=120.0)
        # LangGraph 会把秒数规范化成 TimeoutPolicy(run_timeout=...) 再挂在节点上
        node_timeout = graph.nodes["agent"].timeout
        assert getattr(node_timeout, "run_timeout", node_timeout) == 120.0
        assert graph.nodes["agent"].retry_policy.max_attempts == 2

    def test_zero_timeout_means_no_timeout(self):
        """0 不能被理解成"立刻超时"。"""
        assert build_agent_graph(MagicMock(), timeout=0).nodes["agent"].timeout is None


class TestRetryBehavior:
    @pytest.mark.asyncio
    async def test_transient_timeout_is_retried(self):
        llm = FlakyLLM(TimeoutError("upstream timeout"))
        compiled = compile_agent(llm, retry_policy=_fast_policy())

        result = await compiled.ainvoke(
            {"messages": [HumanMessage(content="你好")]},
            {"configurable": {"llm": llm, "tools_by_name": {}}},
        )

        assert llm.calls == 2
        assert result["messages"][-1].content == "重试成功"

    @pytest.mark.asyncio
    async def test_retry_gives_up_after_max_attempts(self):
        llm = FlakyLLM(TimeoutError("always down"), fail_times=99)
        compiled = compile_agent(llm, retry_policy=_fast_policy(max_attempts=3))

        with pytest.raises(TimeoutError):
            await compiled.ainvoke(
                {"messages": [HumanMessage(content="你好")]},
                {"configurable": {"llm": llm, "tools_by_name": {}}},
            )
        assert llm.calls == 3

    @pytest.mark.asyncio
    async def test_programming_error_is_not_retried(self):
        llm = FlakyLLM(ValueError("bad request"), fail_times=99)
        compiled = compile_agent(llm, retry_policy=_fast_policy(max_attempts=3))

        with pytest.raises(ValueError):
            await compiled.ainvoke(
                {"messages": [HumanMessage(content="你好")]},
                {"configurable": {"llm": llm, "tools_by_name": {}}},
            )
        assert llm.calls == 1  # 只尝试一次，重试对 4xx/代码错误无意义


# ── #16 token 计量（2026-10-22）───────────────────────────────────────────────


class TestUsageRecording:
    """`call_model` 必须把用量写进 `usage_sink`，且**永远不因此抛异常**。"""

    @pytest.mark.asyncio
    async def test_usage_is_appended_to_sink(self):
        sink: list = []
        llm = MockLLM(
            usage_metadata={"input_tokens": 120, "output_tokens": 30, "total_tokens": 150}
        )

        await call_model(
            {"messages": [HumanMessage(content="你好")]},
            config={"configurable": {"llm": llm, "usage_sink": sink}},
        )

        assert len(sink) == 1
        assert sink[0].total_tokens == 150
        assert sink[0].input_tokens == 120
        assert sink[0].output_tokens == 30

    @pytest.mark.asyncio
    async def test_missing_usage_records_zero_without_raising(self):
        """供应商不回报 usage 是常态（longcat 就缺），只能记 0，不能炸对话。"""
        sink: list = []
        await call_model(
            {"messages": [HumanMessage(content="你好")]},
            config={"configurable": {"llm": MockLLM(), "usage_sink": sink}},
        )

        assert len(sink) == 1
        assert sink[0].is_empty

    @pytest.mark.asyncio
    async def test_no_sink_is_safe(self):
        """老的调用点（没传 usage_sink）必须行为不变。"""
        result = await call_model(
            {"messages": [HumanMessage(content="你好")]},
            config={"configurable": {"llm": MockLLM()}},
        )
        assert result["messages"][0].content == "模型回复"

    @pytest.mark.asyncio
    async def test_non_list_sink_is_ignored(self):
        """脏配置（比如误传了字符串）不能让节点崩。"""
        result = await call_model(
            {"messages": [HumanMessage(content="你好")]},
            config={"configurable": {"llm": MockLLM(), "usage_sink": "oops"}},
        )
        assert result["next"] == "end"

    @pytest.mark.asyncio
    async def test_multi_step_react_accumulates(self):
        """一次问答里模型被调用多次（工具前后各一次）→ sink 必须逐次累加。"""
        sink: list = []
        config = {
            "configurable": {
                "llm": MockLLM(
                    tool_calls=[{"name": "t", "args": {}, "id": "c1"}],
                    usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                ),
                "usage_sink": sink,
            }
        }

        await call_model({"messages": [HumanMessage(content="查一下")]}, config=config)
        await call_model({"messages": [HumanMessage(content="再查")]}, config=config)

        assert [item.total_tokens for item in sink] == [15, 15]
