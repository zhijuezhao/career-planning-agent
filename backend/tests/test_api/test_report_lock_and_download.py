"""S12 建议项：报告生成互斥（F3）与下载缺文件业务码（F4）。"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.models.report_record import ReportRecord
from app.domain.models.student_profile import StudentProfile
from app.utils.advisory_lock import release_report_lock, try_acquire_report_lock
from sqlalchemy import delete
from tests.conftest import test_session_factory


def _seed(user_id: int) -> dict[str, int]:
    async def _inner():
        async with test_session_factory() as session:
            if await session.get(StudentProfile, user_id) is None:
                session.add(StudentProfile(user_id=user_id))
                await session.flush()
            snap = ProfileSnapshot(
                user_id=user_id,
                profile_id=user_id,
                form_raw_json={},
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
                description="下载缺文件测试",
                report_text="# 正文",
            )
            session.add(report)
            await session.commit()
            return {"snapshot_id": snap.id, "report_id": report.id}

    return asyncio.run(_inner())


def _cleanup(ids: dict[str, int]) -> None:
    async def _inner():
        async with test_session_factory() as session:
            await session.execute(delete(ReportRecord).where(ReportRecord.id == ids["report_id"]))
            await session.execute(delete(ProfileSnapshot).where(ProfileSnapshot.id == ids["snapshot_id"]))
            await session.commit()

    asyncio.run(_inner())


@pytest.fixture(scope="module")
def seeded(client, authed_user):
    ids = _seed(authed_user.id)
    yield ids
    _cleanup(ids)


def test_report_lock_is_exclusive():
    """锁本身：同一 (user, snapshot) 第二次拿不到；释放后可再拿。"""

    async def _inner():
        first = await try_acquire_report_lock(424242, 424242)
        assert first is not None, "首次获取锁应成功"
        second = await try_acquire_report_lock(424242, 424242)
        assert second is None, "同一用户+快照第二次应拿不到锁"
        await release_report_lock(first, 424242, 424242)
        third = await try_acquire_report_lock(424242, 424242)
        assert third is not None, "释放后应能重新获取"
        await release_report_lock(third, 424242, 424242)

    asyncio.run(_inner())


def test_generate_conflicts_when_lock_held(client, authed_user, seeded, monkeypatch):
    """锁被占用时接口返回 409 + Retry-After（用 monkeypatch 模拟占用，避免跨事件循环）。"""
    import app.api.v1.reports as reports_module

    async def fake_try_acquire(user_id: int, snapshot_id: int):
        return None

    async def fake_release(connection, user_id: int, snapshot_id: int):
        return None

    monkeypatch.setattr(reports_module, "try_acquire_report_lock", fake_try_acquire)
    monkeypatch.setattr(reports_module, "release_report_lock", fake_release)
    body = {
        "profile_snapshot_id": seeded["snapshot_id"],
        "matching_results": [
            {"job_profile_id": 1, "match_score": 0.9},
            {"job_profile_id": 2, "match_score": 0.8},
            {"job_profile_id": 3, "match_score": 0.7},
        ],
    }
    headers = {"Authorization": client.headers["Authorization"]}
    resp = client.post("/api/v1/reports/generate", json=body, headers=headers)
    assert resp.status_code == 409, resp.text
    assert "正在生成" in resp.json()["detail"]
    assert resp.headers.get("retry-after") == "10"


def test_download_missing_file_returns_404(client, authed_user, seeded, monkeypatch):
    """ensure_report_word 返回不存在的路径 → 404 + 具体文案，而不是 500/200 空文件。"""
    import app.api.v1.reports as reports_module

    async def fake_ensure(rec, db):
        return "/nonexistent/report.docx"

    monkeypatch.setattr(reports_module, "ensure_report_word", fake_ensure)
    headers = {"Authorization": client.headers["Authorization"]}
    resp = client.get(f"/api/v1/reports/records/{seeded['report_id']}/download", headers=headers)
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == "报告文件缺失"
