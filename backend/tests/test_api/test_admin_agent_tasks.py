"""F0：管理端 Agent 任务 API。"""

from __future__ import annotations

import time

from app.domain.models.agent_task import AgentTask
from app.domain.services import agent_task_service
from fastapi.testclient import TestClient
from tests.conftest import test_session_factory

_TS = str(int(time.time() * 1000))


def _cleanup(task_id: int) -> None:
    import asyncio

    async def _run():
        async with test_session_factory() as session:
            task = await session.get(AgentTask, task_id)
            if task is not None:
                await session.delete(task)
                await session.commit()

    asyncio.run(_run())


def test_create_list_detail_and_start(
    client: TestClient, admin_token: str, monkeypatch
):
    # TestClient 每个请求一个临时 loop；真实后台 Runner 会在这个 loop 关闭后
    # 留下未归还连接。API 契约只验证 202 与状态落库，Runner 由 core 测试覆盖。
    monkeypatch.setattr(
        agent_task_service, "schedule_task_run", lambda task_id: None
    )
    payload = {
        "task_type": "noop",
        "task_key": f"api-noop-{_TS}",
        "input": {"case": _TS},
    }
    resp = client.post(
        "/api/v1/admin/agent/tasks",
        json=payload,
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 201, resp.text
    task_id = resp.json()["id"]
    try:
        listed = client.get(
            "/api/v1/admin/agent/tasks",
            params={"task_type": "noop", "limit": 100},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert listed.status_code == 200
        assert listed.json()["total"] >= 1
        assert any(item["id"] == task_id for item in listed.json()["items"])

        detail = client.get(
            f"/api/v1/admin/agent/tasks/{task_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert detail.status_code == 200
        assert detail.json()["task_key"] == payload["task_key"]
        assert detail.json()["steps"] == []

        started = client.post(
            f"/api/v1/admin/agent/tasks/{task_id}/start",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert started.status_code == 202
    finally:
        _cleanup(task_id)


def test_unknown_task_type_returns_400(client: TestClient, admin_token: str):
    resp = client.post(
        "/api/v1/admin/agent/tasks",
        json={"task_type": "not_exists_xxx"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 400


def test_requires_admin(client: TestClient):
    assert client.get("/api/v1/admin/agent/tasks").status_code == 401


def test_workflows_and_board(client: TestClient, admin_token: str, monkeypatch):
    """白板：说明书可读、任务白板按说明书出节点、不存在的任务 404。"""
    monkeypatch.setattr(agent_task_service, "schedule_task_run", lambda task_id: None)
    headers = {"Authorization": f"Bearer {admin_token}"}

    workflows = client.get("/api/v1/admin/agent/tasks/workflows", headers=headers)
    assert workflows.status_code == 200, workflows.text
    types = {item["task_type"] for item in workflows.json()["workflows"]}
    assert {"job_collect", "industry_automation", "industry_discovery"} <= types
    job_collect = next(w for w in workflows.json()["workflows"] if w["task_type"] == "job_collect")
    assert [step["key"] for step in job_collect["steps"]] == [
        "load_targets",
        "fetch_and_stage",
        "pipeline",
    ]
    assert all(step["on_failure"] for step in job_collect["steps"])

    discovery = next(w for w in workflows.json()["workflows"] if w["task_type"] == "industry_discovery")
    assert [step["key"] for step in discovery["steps"]][0] == "discover_industries"

    resp = client.post(
        "/api/v1/admin/agent/tasks",
        json={"task_type": "job_collect", "task_key": f"board-{_TS}", "input": {"keyword": "前端开发"}},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    task_id = resp.json()["id"]
    try:
        board = client.get(f"/api/v1/admin/agent/tasks/{task_id}/board", headers=headers)
        assert board.status_code == 200, board.text
        data = board.json()
        assert data["workflow"]["task_type"] == "job_collect"
        assert [n["status"] for n in data["nodes"]] == ["pending", "pending", "pending"]
        assert data["terminal"] is False

        missing = client.get("/api/v1/admin/agent/tasks/99999999/board", headers=headers)
        assert missing.status_code == 404
    finally:
        _cleanup(task_id)
