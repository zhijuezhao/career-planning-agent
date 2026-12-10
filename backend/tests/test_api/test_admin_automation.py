"""S4.4：调度配置接入浏览器采集。

对应必须能被证伪的错误实现：
- 管理端下拉/接口仍然只认旧的 `bosshunter`，新的 `boss_browser` 存不进去；
- 填错采集源时返回 409/500 而不是可读的 400；
- `due_schedules` 里还留着"跳过 bosshunter"的分支，历史配置永远不会跑。
"""

from __future__ import annotations

import asyncio
import time

from app.domain.models.scheduler import JobUpdateSchedule
from app.domain.services import automation_service
from fastapi.testclient import TestClient
from tests.conftest import test_session_factory

_TS = str(int(time.time() * 1000))


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _drop(schedule_id: int) -> None:
    async def _run() -> None:
        async with test_session_factory() as session:
            row = await session.get(JobUpdateSchedule, schedule_id)
            if row is not None:
                await session.delete(row)
                await session.commit()

    asyncio.run(_run())


def test_sources_endpoint_lists_only_registered_adapters(client: TestClient, admin_token: str) -> None:
    resp = client.get("/api/v1/admin/automation/sources", headers=_headers(admin_token))
    assert resp.status_code == 200, resp.text
    sources = {item["name"]: item for item in resp.json()["sources"]}
    assert "boss_browser" in sources
    assert "bosshunter" not in sources, "旧名字不该再出现在下拉里"
    assert sources["boss_browser"]["requires_login"] is True, "浏览器采集必须提示需要登录态"


def test_create_schedule_accepts_the_browser_source(client: TestClient, admin_token: str) -> None:
    resp = client.post(
        "/api/v1/admin/automation/schedules",
        json={
            "source_key": f"s44-browser-{_TS}",
            "source_name": "BOSS 浏览器采集",
            "source_type": "boss_browser",
            "keywords": "前端开发",
            "interval_days": 1,
        },
        headers=_headers(admin_token),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    try:
        assert body["source_type"] == "boss_browser"
    finally:
        _drop(body["id"])


def test_create_schedule_migrates_the_legacy_source_name(client: TestClient, admin_token: str) -> None:
    """历史配置写的是 bosshunter：存进去要自动改成能跑的适配器名。"""
    resp = client.post(
        "/api/v1/admin/automation/schedules",
        json={
            "source_key": f"s44-legacy-{_TS}",
            "source_name": "旧配置",
            "source_type": "bosshunter",
            "interval_days": 1,
        },
        headers=_headers(admin_token),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    try:
        assert body["source_type"] == "boss_browser"
    finally:
        _drop(body["id"])


def test_create_schedule_rejects_an_unknown_source_with_readable_reason(
    client: TestClient, admin_token: str
) -> None:
    resp = client.post(
        "/api/v1/admin/automation/schedules",
        json={"source_key": f"s44-bad-{_TS}", "source_name": "错源", "source_type": "tianya"},
        headers=_headers(admin_token),
    )
    assert resp.status_code == 400, resp.text
    detail = resp.json()["detail"]
    assert "未知采集源" in detail and "boss_browser" in detail, "要把可用源列出来，别只报一句失败"


def test_patch_validates_source_and_reports_404_only_for_missing_schedules(
    client: TestClient, admin_token: str
) -> None:
    created = client.post(
        "/api/v1/admin/automation/schedules",
        json={"source_key": f"s44-patch-{_TS}", "source_name": "改源", "source_type": "shixiseng"},
        headers=_headers(admin_token),
    )
    assert created.status_code == 201, created.text
    schedule_id = created.json()["id"]
    try:
        bad = client.patch(
            f"/api/v1/admin/automation/schedules/{schedule_id}",
            json={"source_type": "tianya"},
            headers=_headers(admin_token),
        )
        assert bad.status_code == 400, bad.text
        assert "未知采集源" in bad.json()["detail"]

        missing = client.patch(
            "/api/v1/admin/automation/schedules/999999",
            json={"keywords": "后端"},
            headers=_headers(admin_token),
        )
        assert missing.status_code == 404
    finally:
        _drop(schedule_id)


def test_due_schedules_no_longer_skip_legacy_bosshunter_rows() -> None:
    """历史遗留的 bosshunter 配置必须出现在到期列表里（否则永远跑不起来）。"""
    schedule_id = 0

    async def _prepare() -> int:
        async with test_session_factory() as session:
            row = JobUpdateSchedule(
                source_key=f"s44-due-{_TS}",
                source_name="旧配置",
                source_type="bosshunter",
                keywords="前端",
                interval_days=1,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return row.id

    async def _due() -> list[int]:
        async with test_session_factory() as session:
            rows = await automation_service.due_schedules(session)
            return [row.id for row in rows]

    try:
        schedule_id = asyncio.run(_prepare())
        assert schedule_id in asyncio.run(_due())
    finally:
        if schedule_id:
            _drop(schedule_id)

