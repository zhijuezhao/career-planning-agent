import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from app.domain.models.report import ChatMessage, ChatSession
from app.domain.services.chat_service import (
    create_chat_session,
    delete_chat_session,
    get_chat_messages,
    get_chat_session,
    list_chat_sessions,
    save_chat_message,
)
from app.infrastructure.database import async_session_factory
from app.main import app
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

client = TestClient(app)


def _tokens_used(message_id: int) -> int:
    """读一条 chat_message 的 tokens_used（#16：从恒 0 改为真值的验证点）。"""

    async def _run() -> int:
        async with async_session_factory() as session:
            row = await session.get(ChatMessage, message_id)
            return int(row.tokens_used or 0)

    return asyncio.run(_run())


# ── Helpers ──────────────────────────────────────────────────────────────────


class MockScalarResult:
    def __init__(self, rows):
        self._rows = rows

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None

    def scalars(self):
        return self

    def all(self):
        return self._rows


# ── chat_service.py tests ───────────────────────────────────────────────────


class TestChatService:
    @pytest.mark.asyncio
    async def test_create_chat_session(self):
        from unittest.mock import AsyncMock

        session = AsyncMock()
        result = await create_chat_session(session, user_id=1, title="测试会话")

        assert result.user_id == 1
        assert result.title == "测试会话"
        session.add.assert_called_once()
        session.flush.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_create_chat_session_default_title(self):
        from unittest.mock import AsyncMock

        session = AsyncMock()
        result = await create_chat_session(session, user_id=1)

        assert result.title == "新的对话"

    @pytest.mark.asyncio
    async def test_list_chat_sessions(self):
        from unittest.mock import AsyncMock, MagicMock

        s1 = ChatSession(id=uuid4(), user_id=1, title="会话1")
        s2 = ChatSession(id=uuid4(), user_id=1, title="会话2")

        mock_session = AsyncMock()
        count_result = MagicMock()
        count_result.scalar.return_value = 2
        # 第一次 execute 是 COUNT(*)，第二次才是分页列表
        mock_session.execute.side_effect = [count_result, MockScalarResult([s1, s2])]

        items, total = await list_chat_sessions(mock_session, user_id=1)

        assert total == 2
        assert len(items) == 2
        assert mock_session.execute.await_count == 2

    @pytest.mark.asyncio
    async def test_get_chat_session_found(self):
        from unittest.mock import AsyncMock

        sid = uuid4()
        cs = ChatSession(id=sid, user_id=1, title="测试")

        mock_session = AsyncMock()
        mock_session.execute.return_value = MockScalarResult([cs])

        result = await get_chat_session(mock_session, sid, user_id=1)
        assert result is not None
        assert result.id == sid

    @pytest.mark.asyncio
    async def test_get_chat_session_not_found(self):
        from unittest.mock import AsyncMock

        mock_session = AsyncMock()
        mock_session.execute.return_value = MockScalarResult([])

        result = await get_chat_session(mock_session, uuid4(), user_id=1)
        assert result is None

    @pytest.mark.asyncio
    async def test_delete_chat_session_success(self):
        from unittest.mock import AsyncMock

        sid = uuid4()
        cs = ChatSession(id=sid, user_id=1, title="测试")

        mock_session = AsyncMock()
        mock_session.execute.return_value = MockScalarResult([cs])

        result = await delete_chat_session(mock_session, sid, user_id=1)
        assert result is True
        mock_session.delete.assert_called_once_with(cs)

    @pytest.mark.asyncio
    async def test_delete_chat_session_not_found(self):
        from unittest.mock import AsyncMock

        mock_session = AsyncMock()
        mock_session.execute.return_value = MockScalarResult([])

        result = await delete_chat_session(mock_session, uuid4(), user_id=1)
        assert result is False

    @pytest.mark.asyncio
    async def test_save_chat_message(self):
        from unittest.mock import AsyncMock

        session = AsyncMock()
        result = await save_chat_message(
            session, session_id=uuid4(), role="user", content="你好",
        )

        assert result.role == "user"
        assert result.content == "你好"
        session.add.assert_called_once()

    @pytest.mark.asyncio
    async def test_get_chat_messages(self):
        from unittest.mock import AsyncMock

        sid = uuid4()
        msgs = [ChatMessage(id=1, session_id=sid, role="user", content="你好")]
        mock_session = AsyncMock()
        mock_session.execute.return_value = MockScalarResult(msgs)

        result = await get_chat_messages(mock_session, sid)
        assert len(result) == 1
        assert result[0].content == "你好"


# ── chat.py (API) integration tests ─────────────────────────────────────────


@pytest.fixture(scope="module")
def auth_setup():
    """Register a test user and get auth token."""
    resp = client.post(
        "/api/v1/auth/register",
        json={"username": "chattest3", "password": "test123456"},
    )
    if resp.status_code == 201:
        user_id = resp.json()["id"]
    else:
        resp = client.post(
            "/api/v1/auth/login",
            json={"username": "chattest3", "password": "test123456"},
        )
        user_id = resp.json().get("user_id", 0)

    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "chattest3", "password": "test123456"},
    )
    token = resp.json()["access_token"]
    return {"token": token, "user_id": user_id}


class TestChatAPI:
    """Integration tests using TestClient + real DB."""

    def test_create_session(self, auth_setup):
        resp = client.post(
            "/api/v1/chat/sessions",
            json={"title": "API测试会话"},
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert "id" in data
        assert data["title"] == "API测试会话"
        pytest.chat_session_id = data["id"]

    def test_list_sessions(self, auth_setup):
        resp = client.get(
            "/api/v1/chat/sessions",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "total" in data
        assert "items" in data
        assert len(data["items"]) >= 1

    def test_list_sessions_rejects_negative_skip(self, auth_setup):
        """边界：skip=-1 必须在入口被拦成 422，不能漏到 SQL 变成负 OFFSET。"""
        resp = client.get(
            "/api/v1/chat/sessions",
            params={"skip": -1},
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        assert resp.status_code == 422

    def test_get_session(self, auth_setup):
        sid = getattr(pytest, "chat_session_id", None)
        if not sid:
            pytest.skip("No session id from previous test")

        resp = client.get(
            f"/api/v1/chat/sessions/{sid}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == sid
        assert "messages" in data

    def test_get_session_not_found(self, auth_setup):
        resp = client.get(
            f"/api/v1/chat/sessions/{uuid4()}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        assert resp.status_code == 404

    def test_delete_session(self, auth_setup):
        resp = client.post(
            "/api/v1/chat/sessions",
            json={"title": "待删除会话"},
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        sid = resp.json()["id"]

        resp = client.delete(
            f"/api/v1/chat/sessions/{sid}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        assert resp.status_code == 204

    def test_delete_session_not_found(self, auth_setup):
        resp = client.delete(
            f"/api/v1/chat/sessions/{uuid4()}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        assert resp.status_code == 404

    def test_send_message_unauthorized(self, auth_setup):
        resp = client.post(
            f"/api/v1/chat/sessions/{uuid4()}/messages",
            json={"content": "你好"},
        )
        assert resp.status_code in (401, 422)

    def test_send_message_session_not_found(self, auth_setup):
        resp = client.post(
            f"/api/v1/chat/sessions/{uuid4()}/messages",
            json={"content": "你好"},
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        assert resp.status_code == 404

    def test_send_message_sse_stream(self, auth_setup):
        """Test SSE streaming with mocked LLM gateway."""
        # Create a new session for this test
        resp = client.post(
            "/api/v1/chat/sessions",
            json={"title": "SSE测试会话"},
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        sid = resp.json()["id"]

        async def mock_astream_events(*args, **kwargs):
            yield {
                "event": "on_chat_model_stream",
                "data": {"chunk": {"content": "你好"}},
            }
            yield {
                "event": "on_chat_model_stream",
                "data": {"chunk": {"content": "！"}},
            }
            yield {
                "event": "on_chat_model_stream",
                "data": {"chunk": {"content": "我是AI助手。"}},
            }

        mock_agent = MagicMock()
        mock_agent.astream_events = mock_astream_events

        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = MagicMock()

        mock_gateway = MagicMock()
        mock_gateway.get_model.return_value = mock_llm
        mock_gateway.current_model = "deepseek"

        with patch("app.api.v1.chat.get_llm_gateway", return_value=mock_gateway), \
             patch("app.api.v1.chat.compile_agent", return_value=mock_agent), \
             patch("app.api.v1.chat.knowledge_count", AsyncMock(return_value=0)):
            resp = client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "你好"},
                headers={"Authorization": f"Bearer {auth_setup['token']}"},
            )

        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers.get("content-type", "")

        import json

        events = []
        for line in resp.text.strip().split("\n\n"):
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))

        token_events = [e for e in events if e["type"] == "token"]
        done_events = [e for e in events if e["type"] == "done"]
        notice_events = [e for e in events if e["type"] == "notice"]

        assert len(token_events) >= 1
        assert len(done_events) == 1
        assert done_events[0]["session_id"] == sid
        assert notice_events and notice_events[0]["level"] == "warn"

        resp2 = client.get(
            f"/api/v1/chat/sessions/{sid}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        messages = resp2.json()["messages"]
        assistant_msgs = [m for m in messages if m["role"] == "assistant"]
        assert len(assistant_msgs) >= 1

    def test_send_message_retry_drops_partial_output(self, auth_setup):
        """#11：agent 节点重试时，半截流式输出**不能**被拼进落库正文。

        真实链路里 ``AttemptTracker`` 靠 ``on_chat_model_start`` / ``_end`` 识别重试：
        一次调用没等到 ``end`` 就来了下一次 ``start``，说明是重试 → 截回起点。
        这里用假事件流复现「流出半截 → 连接断 → 重放成功」。
        """
        sid = self._new_session(auth_setup, "重试截断测试")

        async def mock_astream_events(*args, **kwargs):
            yield {"event": "on_chat_model_start", "data": {}}
            yield {"event": "on_chat_model_stream", "data": {"chunk": {"content": "半截"}}}
            # ← 这里没有 on_chat_model_end：连接中断，LangGraph 重放了这一节点
            yield {"event": "on_chat_model_start", "data": {}}
            yield {"event": "on_chat_model_stream", "data": {"chunk": {"content": "完整回答"}}}
            yield {"event": "on_chat_model_end", "data": {}}

        mock_agent = MagicMock()
        mock_agent.astream_events = mock_astream_events

        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = MagicMock()

        mock_gateway = MagicMock()
        mock_gateway.get_model.return_value = mock_llm
        mock_gateway.current_model = "deepseek"

        with patch("app.api.v1.chat.get_llm_gateway", return_value=mock_gateway), \
             patch("app.api.v1.chat.compile_agent", return_value=mock_agent):
            resp = client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "你好"},
                headers={"Authorization": f"Bearer {auth_setup['token']}"},
            )

        assert resp.status_code == 200

        saved = client.get(
            f"/api/v1/chat/sessions/{sid}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        ).json()["messages"]
        assistant = [m for m in saved if m["role"] == "assistant"][-1]

        assert "完整回答" in assistant["content"]
        assert "半截" not in assistant["content"], "重试前的半截输出被拼进了落库正文"

    def test_send_message_records_real_token_usage(self, auth_setup):
        """#16：agent 真的调了模型 → `tokens_used` 必须是真实值（此前恒为 0）。

        这里**不** patch `compile_agent`：让真实图跑起来，只把网关换成一个返回
        带 `usage_metadata` 的 `AIMessage` 的假模型，验证
        `call_model → usage_sink → chat.py → save_chat_message` 这条链是通的。
        """
        sid = self._new_session(auth_setup, "token计量测试")

        class _FakeUsageLLM:
            def bind_tools(self, tools):
                return self

            async def ainvoke(self, messages, **kwargs):
                return AIMessage(
                    content="这是一段回答。",
                    tool_calls=[],
                    usage_metadata={
                        "input_tokens": 120,
                        "output_tokens": 30,
                        "total_tokens": 150,
                    },
                )

        mock_gateway = MagicMock()
        mock_gateway.get_model.return_value = _FakeUsageLLM()
        mock_gateway.current_model = "deepseek"

        with patch("app.api.v1.chat.get_llm_gateway", return_value=mock_gateway):
            resp = client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "你好"},
                headers={"Authorization": f"Bearer {auth_setup['token']}"},
            )

        assert resp.status_code == 200
        done = [e for e in self._events(resp) if e["type"] == "done"]
        assert len(done) == 1
        assert _tokens_used(done[0]["message_id"]) == 150

    def test_l1_workflow_records_zero_tokens(self, auth_setup, ensure_some_jobs):
        """L1 工作流**真的**是 0 token —— 落库的 0 必须是事实，不是没统计。"""
        sid = self._new_session(auth_setup, "工作流token测试")

        resp = client.post(
            f"/api/v1/chat/sessions/{sid}/messages",
            json={"content": "岗位列表"},
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )

        assert resp.status_code == 200
        done = [e for e in self._events(resp) if e["type"] == "done"]
        assert _tokens_used(done[0]["message_id"]) == 0

    # ── #21 引用溯源（2026-10-22）─────────────────────────────────────────────

    def test_l1_workflow_message_carries_job_sources(self, auth_setup, ensure_some_jobs):
        """L1 岗位列表 → 每条列出的岗位都成为落库依据，并能从会话接口读回来。"""
        sid = self._new_session(auth_setup, "溯源测试")

        resp = client.post(
            f"/api/v1/chat/sessions/{sid}/messages",
            json={"content": "岗位列表"},
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        assert resp.status_code == 200

        detail = client.get(
            f"/api/v1/chat/sessions/{sid}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        ).json()
        assistant = [m for m in detail["messages"] if m["role"] == "assistant"][-1]

        assert assistant["sources"], "工作流回答必须带溯源信息"
        assert all(item["kind"] == "job" for item in assistant["sources"])
        assert all(item["id"] > 0 for item in assistant["sources"])
        # 与下发的表格行数一一对应
        assert len(assistant["sources"]) == len(assistant["viz"][0]["rows"])

    def test_agent_message_records_called_tools_as_sources(self, auth_setup):
        """agent 路径说不清具体行，但必须说清"用了哪些工具"。"""
        sid = self._new_session(auth_setup, "工具溯源测试")

        async def mock_astream_events(*args, **kwargs):
            yield {"event": "on_chat_model_start", "data": {}}
            yield {"event": "on_tool_start", "name": "job_search", "data": {}}
            yield {"event": "on_tool_end", "name": "job_search", "data": {}}
            yield {"event": "on_tool_end", "name": "user_snapshot", "data": {}}
            yield {"event": "on_chat_model_stream", "data": {"chunk": {"content": "结论"}}}
            yield {"event": "on_chat_model_end", "data": {}}

        mock_agent = MagicMock()
        mock_agent.astream_events = mock_astream_events

        mock_llm = MagicMock()
        mock_llm.bind_tools.return_value = MagicMock()
        mock_gateway = MagicMock()
        mock_gateway.get_model.return_value = mock_llm
        mock_gateway.current_model = "deepseek"

        with patch("app.api.v1.chat.get_llm_gateway", return_value=mock_gateway), \
             patch("app.api.v1.chat.compile_agent", return_value=mock_agent):
            resp = client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "帮我看看适合什么岗位"},
                headers={"Authorization": f"Bearer {auth_setup['token']}"},
            )
        assert resp.status_code == 200

        detail = client.get(
            f"/api/v1/chat/sessions/{sid}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        ).json()
        assistant = [m for m in detail["messages"] if m["role"] == "assistant"][-1]

        # 只有 on_tool_end 才算依据（on_tool_start 可能失败），且保序
        assert assistant["sources"] == [
            {"kind": "tool", "name": "job_search"},
            {"kind": "tool", "name": "user_snapshot"},
        ]

    def test_legacy_message_without_sources_is_served_as_null(self, auth_setup):
        """老数据 sources 为 NULL —— 接口必须照常返回，不能 500。"""
        sid = self._new_session(auth_setup, "老数据兼容测试")

        async def _seed() -> None:
            async with async_session_factory() as session:
                await save_chat_message(session, sid, "assistant", "旧回答")
                await session.commit()

        asyncio.run(_seed())

        detail = client.get(
            f"/api/v1/chat/sessions/{sid}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        )
        assert detail.status_code == 200
        assistant = [m for m in detail.json()["messages"] if m["role"] == "assistant"][-1]
        assert assistant["sources"] is None

    # ── agent 链（2026-09-25 修复：恢复 ReAct + 安全闸门 + 工具事件）─────────────

    def _new_session(self, auth_setup, title: str) -> str:
        return client.post(
            "/api/v1/chat/sessions",
            json={"title": title},
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        ).json()["id"]

    @staticmethod
    def _events(resp) -> list[dict]:
        import json

        return [
            json.loads(line[6:])
            for line in resp.text.strip().split("\n\n")
            if line.startswith("data: ")
        ]

    def test_send_message_refuses_unsafe_input(self, auth_setup):
        """输入侧内容安全：命中歧视/虚假承诺规则 → **不调模型**，直接拒答。

        安全不该依赖模型"想起来调用 content_safety_check 工具"，故这里是确定性前置检查。
        """
        sid = self._new_session(auth_setup, "安全测试会话")

        with patch("app.api.v1.chat.compile_agent") as mock_compile:
            resp = client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "帮我写一条仅限男性的招聘要求"},
                headers={"Authorization": f"Bearer {auth_setup['token']}"},
            )
            assert resp.status_code == 200
            mock_compile.assert_not_called()  # 关键断言：违规输入根本没进模型

        events = self._events(resp)
        tokens = [e for e in events if e["type"] == "token"]
        assert any("抱歉" in e["content"] for e in tokens)
        assert [e["type"] for e in events if e["type"] == "done"] == ["done"]

        # 拒答也要落库，否则历史里只剩用户那条孤独的消息
        detail = client.get(
            f"/api/v1/chat/sessions/{sid}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        ).json()
        assistant_msgs = [m for m in detail["messages"] if m["role"] == "assistant"]
        assert assistant_msgs and "抱歉" in assistant_msgs[-1]["content"]

    def test_send_message_l1_workflow_skips_agent_and_emits_viz(self, auth_setup, ensure_some_jobs):
        """C1：L1 命中的问题 **0 token** —— 不进 agent、不取模型，并下发 viz。

        这是"能走工作流就不用 agent"（§11 用户原话）的第一条可执行验收：
        用 mock 盯着 `compile_agent` 与 `gateway.get_model`，两者都**不许被调用**。

        ⚠️ 需要库**非空**：空库时 L1 `job_catalog` 会**故意不发图**（不编数据）。
        全量跑时这条靠 `test_admin_jobs` 泄漏的岗位"碰巧"通过 —— 单独跑 / 清库后就会红，
        所以用 `ensure_some_jobs` 显式保证（见该 fixture 的说明）。
        """
        sid = self._new_session(auth_setup, "L1 工作流会话")

        mock_gateway = MagicMock()
        mock_gateway.current_model = "deepseek"

        with patch("app.api.v1.chat.get_llm_gateway", return_value=mock_gateway), patch(
            "app.api.v1.chat.compile_agent"
        ) as mock_compile:
            resp = client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "有哪些岗位"},
                headers={"Authorization": f"Bearer {auth_setup['token']}"},
            )
            # 关键断言：0 token 路径根本没碰模型
            mock_compile.assert_not_called()
            mock_gateway.get_model.assert_not_called()

        assert resp.status_code == 200
        events = self._events(resp)
        assert [e["type"] for e in events if e["type"] == "done"] == ["done"]
        assert any(e["type"] == "token" for e in events)

        viz_events = [e for e in events if e["type"] == "viz"]
        assert viz_events, "L1 工作流应该下发 viz 事件"
        assert len(viz_events) >= 1
        assert all({"kind", "title"} <= set(e) for e in viz_events)
        assert "tool" not in {e["type"] for e in events}  # 没进 agent 就不会有工具事件

        # 刷新后图还得在 —— 这正是要加 `chat_messages.viz` 这一列的原因
        detail = client.get(
            f"/api/v1/chat/sessions/{sid}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        ).json()
        saved = [m for m in detail["messages"] if m["role"] == "assistant"][-1]
        emitted = [{k: v for k, v in e.items() if k != "type"} for e in viz_events]
        assert saved["viz"] == emitted  # 下发的 == 落库的
        # 注：`tokens_used` / `model_used` 只在**管理端**的 message schema 里，
        # 那两条断言放在 `test_admin_chat.py::TestChatVizExposureC1`。

    def test_send_message_conditional_question_still_uses_agent(self, auth_setup):
        """L1 规则是窄的：带过滤条件的问题（「现在有哪些前端岗位」）必须继续走 agent。

        它和 `test_send_message_emits_tool_events` 用的是同一句话 —— 那条用例断言
        "有 tool 事件"，这条断言"确实进了 agent"。两条一起把 L1 的边界钉住。
        """

        async def mock_astream_events(*args, **kwargs):
            yield {"event": "on_chat_model_stream", "data": {"chunk": {"content": "好的"}}}

        sid = self._new_session(auth_setup, "L1 边界会话")
        mock_agent = MagicMock()
        mock_agent.astream_events = mock_astream_events
        mock_gateway = MagicMock()
        mock_gateway.current_model = "deepseek"

        with patch("app.api.v1.chat.get_llm_gateway", return_value=mock_gateway), patch(
            "app.api.v1.chat.compile_agent", return_value=mock_agent
        ) as mock_compile:
            resp = client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "现在有哪些前端岗位"},
                headers={"Authorization": f"Bearer {auth_setup['token']}"},
            )
            mock_compile.assert_called_once()  # 带条件的问法仍然交给 agent

        assert resp.status_code == 200
        events = self._events(resp)
        assert not [e for e in events if e["type"] == "viz"]

    def test_send_message_emits_tool_events(self, auth_setup):
        """模型调用工具时 SSE 要发 `tool` 事件（前端据此显示"正在检索/生成…"）。"""
        sid = self._new_session(auth_setup, "工具事件会话")

        async def mock_astream_events(*args, **kwargs):
            yield {"event": "on_tool_start", "name": "career_knowledge_search", "data": {}}
            yield {"event": "on_tool_end", "name": "career_knowledge_search", "data": {}}
            yield {"event": "on_chat_model_stream", "data": {"chunk": {"content": "查到 3 条"}}}

        mock_agent = MagicMock()
        mock_agent.astream_events = mock_astream_events
        mock_gateway = MagicMock()
        mock_gateway.current_model = "deepseek"

        with patch("app.api.v1.chat.get_llm_gateway", return_value=mock_gateway), patch(
            "app.api.v1.chat.compile_agent", return_value=mock_agent
        ):
            resp = client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "现在有哪些前端岗位"},
                headers={"Authorization": f"Bearer {auth_setup['token']}"},
            )

        events = self._events(resp)
        tool_events = [e for e in events if e["type"] == "tool"]
        assert [e["phase"] for e in tool_events] == ["start", "end"]
        assert {e["name"] for e in tool_events} == {"career_knowledge_search"}
        assert any(e["type"] == "token" for e in events)

    def test_send_message_streams_tokens_from_real_agent_events(self, auth_setup):
        """用**真实** LangGraph 事件（fake LLM）验证 SSE 映射，而不是手写 mock。

        背景：提交版 `chat.py` 读的是 `event["kind"]`，而 LangChain 的事件字典用的是
        **`event`** 键 → 所有事件都被当成 "" 丢弃（线上表现：回答里只剩追加的免责声明）。
        手写 mock 也照着 `kind` 写，于是这个 bug 长期没被发现。
        这里让 LangChain 自己产出事件（只替换模型），从根上守住键名。
        """
        from langchain_core.language_models.fake_chat_models import FakeListChatModel

        class _FakeLLM(FakeListChatModel):
            """fake 模型不支持 bind_tools，直接返回自身（本用例只验证事件键名）。"""

            def bind_tools(self, tools, **kwargs):  # type: ignore[override]
                return self

        sid = self._new_session(auth_setup, "真实事件键名回归")

        mock_gateway = MagicMock()
        mock_gateway.current_model = "fake"
        mock_gateway.get_model.return_value = _FakeLLM(responses=["真实流式内容"])

        # 只替换网关、**不 patch compile_agent** → 真正跑 agent 图与真实事件流
        with patch("app.api.v1.chat.get_llm_gateway", return_value=mock_gateway):
            resp = client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "你好"},
                headers={"Authorization": f"Bearer {auth_setup['token']}"},
            )

        streamed = "".join(e["content"] for e in self._events(resp) if e["type"] == "token")
        assert "真实流式内容" in streamed

    def test_send_message_appends_disclaimer(self, auth_setup):
        """输出侧合规：助手回答统一追加免责声明，且**流式内容与落库内容一致**。"""
        sid = self._new_session(auth_setup, "免责声明会话")

        async def mock_astream_events(*args, **kwargs):
            yield {"event": "on_chat_model_stream", "data": {"chunk": {"content": "建议多刷算法题。"}}}

        mock_agent = MagicMock()
        mock_agent.astream_events = mock_astream_events
        mock_gateway = MagicMock()
        mock_gateway.current_model = "deepseek"

        with patch("app.api.v1.chat.get_llm_gateway", return_value=mock_gateway), patch(
            "app.api.v1.chat.compile_agent", return_value=mock_agent
        ):
            resp = client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "我该怎么准备"},
                headers={"Authorization": f"Bearer {auth_setup['token']}"},
            )

        streamed = "".join(e["content"] for e in self._events(resp) if e["type"] == "token")
        assert "仅供参考" in streamed  # 流里就带了，不是只写库

        detail = client.get(
            f"/api/v1/chat/sessions/{sid}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        ).json()
        saved = [m for m in detail["messages"] if m["role"] == "assistant"][-1]["content"]
        assert saved == streamed  # 用户看到的 = 库里存的

    def test_tool_viz_reaches_stream_and_db(self, auth_setup):
        """P5：**工具**产出的图（雷达）也要走 SSE 下发 + 落库，与 L1 工作流同一套。

        工具怎么把图交给管道：写进 `config["configurable"]["viz_sink"]`
        （工具结果本身回给模型，`viz` 被 `nodes._split_tool_viz` 摘出来只给前端）。
        这里用一个假 agent 直接写 sink —— 覆盖的是 **chat.py 的收集/下发/落库**这一段。
        """
        sid = self._new_session(auth_setup, "工具产图会话")
        radar = {
            "kind": "radar",
            "title": "六维对比：我 vs Java 工程师",
            "option": {"series": [{"type": "radar", "data": []}]},
        }

        async def mock_astream_events(*args, **kwargs):
            # 模拟 execute_tools 往 sink 里塞图（真实路径见 nodes.execute_tools）
            config = kwargs.get("config") or {}
            sink = (config.get("configurable") or {}).get("viz_sink")
            assert isinstance(sink, list), "chat.py 必须把 viz_sink 传进 configurable"
            sink.append(dict(radar))
            yield {
                "event": "on_chat_model_stream",
                "data": {"chunk": {"content": "看下面这张雷达图。"}},
            }

        mock_agent = MagicMock()
        mock_agent.astream_events = mock_astream_events
        mock_gateway = MagicMock()
        mock_gateway.current_model = "deepseek"

        with patch("app.api.v1.chat.get_llm_gateway", return_value=mock_gateway), patch(
            "app.api.v1.chat.compile_agent", return_value=mock_agent
        ):
            resp = client.post(
                f"/api/v1/chat/sessions/{sid}/messages",
                json={"content": "我和 Java 工程师差在哪"},
                headers={"Authorization": f"Bearer {auth_setup['token']}"},
            )

        events = self._events(resp)
        viz_events = [e for e in events if e["type"] == "viz"]
        assert len(viz_events) == 1, f"工具产出的图没下发：{events}"
        assert viz_events[0]["kind"] == "radar"
        assert viz_events[0]["title"] == radar["title"]

        # 落库：刷新后图还在（这是 C1 立下的目标之一）
        detail = client.get(
            f"/api/v1/chat/sessions/{sid}",
            headers={"Authorization": f"Bearer {auth_setup['token']}"},
        ).json()
        saved_viz = [m for m in detail["messages"] if m["role"] == "assistant"][-1]["viz"]
        assert isinstance(saved_viz, list) and saved_viz
        assert saved_viz[0]["kind"] == "radar"
