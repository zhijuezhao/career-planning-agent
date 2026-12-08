"""S12-3 数据隔离 / 越权专项：A 的资源不能被 B 读写。

覆盖：快照、匹配明细、报告（详情/下载）、简历（详情/雷达/待补维度）、聊天会话、用户资料。
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.models.report_record import ReportRecord
from app.domain.models.resume import Resume
from app.domain.models.student_profile import StudentProfile
from app.main import app
from fastapi.testclient import TestClient
from sqlalchemy import delete
from tests.conftest import test_session_factory


def _register_and_login(prefix: str) -> tuple[str, dict[str, str]]:
    username = f"{prefix}_{int(time.time() * 1000)}"
    password = "pw123456"
    with TestClient(app) as client:
        reg = client.post("/api/v1/auth/register", json={"username": username, "password": password})
        assert reg.status_code == 201, reg.text
        login = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        assert login.status_code == 200, login.text
    return username, {"Authorization": f"Bearer {login.json()['access_token']}"}


def _seed_owner_resources(user_id: int) -> dict[str, int]:
    """直接写库：快照 + 报告 + 简历（避免真跑 LLM）。"""

    async def _inner():
        async with test_session_factory() as session:
            if await session.get(StudentProfile, user_id) is None:
                session.add(StudentProfile(user_id=user_id))
                await session.flush()
            snap = ProfileSnapshot(
                user_id=user_id,
                profile_id=user_id,
                form_raw_json={"resume_form": {}},
                five_layers_json={},
                six_dim_scores_json={},
                embedding=[0.0] * 1024,
                serial_no=uuid.uuid4(),
            )
            session.add(snap)
            await session.flush()
            report = ReportRecord(
                user_id=user_id,
                profile_snapshot_id=snap.id,
                serial_no=uuid.uuid4(),
                description="隔离测试报告",
                report_text="# 隔离测试\n正文",
            )
            resume = Resume(
                user_id=user_id,
                file_name="isolation.pdf",
                file_path="/tmp/isolation.pdf",
                file_size=3,
                content_hash="0" * 64,
                parsed_data={},
                status="parsed",
            )
            session.add_all([report, resume])
            await session.commit()
            return {"snapshot_id": snap.id, "report_id": report.id, "resume_id": resume.id}

    return asyncio.run(_inner())


def _cleanup(user_id: int, ids: dict[str, int]) -> None:
    async def _inner():
        async with test_session_factory() as session:
            await session.execute(delete(ReportRecord).where(ReportRecord.id == ids["report_id"]))
            await session.execute(delete(Resume).where(Resume.id == ids["resume_id"]))
            await session.execute(delete(ProfileSnapshot).where(ProfileSnapshot.id == ids["snapshot_id"]))
            await session.commit()

    asyncio.run(_inner())


@pytest.fixture(scope="module")
def owner(client, authed_user):
    """A：authed_user（client 已带其 token）+ 写库资源。"""
    ids = _seed_owner_resources(authed_user.id)
    owner_headers = {"Authorization": client.headers["Authorization"]}
    session = client.post("/api/v1/chat/sessions", json={"title": "A 的会话"}, headers=owner_headers)
    assert session.status_code == 201, session.text
    yield {
        "headers": owner_headers,
        "ids": ids,
        "chat_session_id": session.json()["id"],
        "user_id": authed_user.id,
    }
    _cleanup(authed_user.id, ids)


@pytest.fixture(scope="module")
def intruder():
    """B：另一个普通用户。"""
    _, headers = _register_and_login("intruder")
    return headers


# ── 快照 ────────────────────────────────────────────────────────────────────


def test_other_user_cannot_read_snapshot(client, intruder, owner):
    resp = client.get(f"/api/v1/profile/snapshots/{owner['ids']['snapshot_id']}", headers=intruder)
    assert resp.status_code == 404, resp.text


def test_other_user_cannot_read_match_records(client, intruder, owner):
    resp = client.get(f"/api/v1/matching/snapshots/{owner['ids']['snapshot_id']}/records", headers=intruder)
    assert resp.status_code == 404, resp.text


# ── 报告 ────────────────────────────────────────────────────────────────────


def test_other_user_cannot_read_report(client, intruder, owner):
    resp = client.get(f"/api/v1/reports/records/{owner['ids']['report_id']}", headers=intruder)
    assert resp.status_code == 404, resp.text


def test_other_user_cannot_download_report(client, intruder, owner):
    resp = client.get(f"/api/v1/reports/records/{owner['ids']['report_id']}/download", headers=intruder)
    assert resp.status_code == 404, resp.text


def test_owner_can_read_own_report(client, owner):
    resp = client.get(f"/api/v1/reports/records/{owner['ids']['report_id']}", headers=owner["headers"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["report_text"]


# ── 简历 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("suffix", ["", "/radar", "/portrait-gaps"])
def test_other_user_cannot_read_resume(client, intruder, owner, suffix: str):
    resp = client.get(f"/api/v1/resume/{owner['ids']['resume_id']}{suffix}", headers=intruder)
    assert resp.status_code in {403, 404}, f"{suffix} 泄露风险：{resp.status_code}"
    assert resp.status_code != 500


# ── 聊天 ────────────────────────────────────────────────────────────────────


def test_other_user_cannot_read_chat_session(client, intruder, owner):
    resp = client.get(f"/api/v1/chat/sessions/{owner['chat_session_id']}", headers=intruder)
    assert resp.status_code == 404, resp.text


def test_other_user_cannot_delete_chat_session(client, intruder, owner):
    resp = client.delete(f"/api/v1/chat/sessions/{owner['chat_session_id']}", headers=intruder)
    assert resp.status_code == 404, resp.text


def test_other_user_cannot_send_to_chat_session(client, intruder, owner):
    resp = client.post(
        f"/api/v1/chat/sessions/{owner['chat_session_id']}/messages",
        json={"content": "越权消息"},
        headers=intruder,
    )
    assert resp.status_code == 404, resp.text


# ── 用户资料 ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_other_user_cannot_touch_user(client, intruder, owner, method: str):
    kwargs = {"headers": intruder}
    if method == "PUT":
        kwargs["json"] = {"email": "hacked@example.com"}
    resp = client.request(method, f"/api/v1/users/{owner['user_id']}", **kwargs)
    assert resp.status_code == 403, f"{method} 应为 403，实际 {resp.status_code}: {resp.text[:120]}"
