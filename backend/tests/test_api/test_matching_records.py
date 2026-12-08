"""S10：匹配明细只读接口 `GET /api/v1/matching/snapshots/{id}/records`。"""

from __future__ import annotations

import asyncio
import time
import uuid

from app.domain.models.job import JobProfile
from app.domain.models.match_record import JobMatchRecord
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.models.student_profile import StudentProfile
from sqlalchemy import delete
from tests.conftest import test_session_factory


def _seed(user_id: int, *, with_records: bool = True) -> dict[str, int | list[int]]:
    suffix = int(time.time() * 1000)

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
                # embedding 非空（Vector(1024)），测试里用零向量占位
                embedding=[0.0] * 1024,
                serial_no=uuid.uuid4(),
            )
            session.add(snap)
            await session.flush()

            jobs = [
                JobProfile(title=f"测试岗位{index}-{suffix}", level="初级", industry="测试行业")
                for index in range(3)
            ]
            session.add_all(jobs)
            await session.flush()

            if with_records:
                session.add_all(
                    [
                        JobMatchRecord(
                            profile_snapshot_id=snap.id,
                            job_profile_id=jobs[0].id,
                            rank=2,
                            score=0.72,
                            status="success",
                            analysis={"vector_similarity": 0.81, "note": "第二条"},
                            rubric_version="2026-10-25.1",
                        ),
                        JobMatchRecord(
                            profile_snapshot_id=snap.id,
                            job_profile_id=jobs[1].id,
                            rank=1,
                            score=0.88,
                            status="success",
                            analysis={"vector_similarity": 0.9, "note": "第一条"},
                            rubric_version="2026-10-25.1",
                        ),
                        JobMatchRecord(
                            profile_snapshot_id=snap.id,
                            job_profile_id=jobs[2].id,
                            rank=3,
                            score=None,
                            status="failed",
                            analysis={"error": "维度分查询失败"},
                        ),
                    ]
                )
            await session.commit()
            return {
                "snapshot_id": snap.id,
                "job_ids": [job.id for job in jobs],
            }

    return asyncio.run(_inner())


def _cleanup(snapshot_id: int, job_ids: list[int]) -> None:
    async def _inner():
        async with test_session_factory() as session:
            await session.execute(
                delete(JobMatchRecord).where(JobMatchRecord.profile_snapshot_id == snapshot_id)
            )
            await session.execute(delete(ProfileSnapshot).where(ProfileSnapshot.id == snapshot_id))
            await session.execute(delete(JobProfile).where(JobProfile.id.in_(job_ids)))
            await session.commit()

    asyncio.run(_inner())


def test_records_ordered_by_rank(client, authed_user):
    seed = _seed(authed_user.id)
    snapshot_id = int(seed["snapshot_id"])
    try:
        res = client.get(f"/api/v1/matching/snapshots/{snapshot_id}/records")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total"] == 3
        assert body["profile_snapshot_id"] == snapshot_id
        items = body["items"]
        assert [item["rank"] for item in items] == [1, 2, 3]
        assert items[0]["score"] == 0.88
        assert items[0]["job_title"].startswith("测试岗位1-")
        assert items[0]["analysis"]["note"] == "第一条"
        assert items[0]["rubric_version"] == "2026-10-25.1"
        # 单条失败的行要保留，score 为 null
        assert items[2]["status"] == "failed"
        assert items[2]["score"] is None
    finally:
        _cleanup(snapshot_id, list(seed["job_ids"]))


def test_snapshot_without_records_returns_empty(client, authed_user):
    seed = _seed(authed_user.id, with_records=False)
    snapshot_id = int(seed["snapshot_id"])
    try:
        res = client.get(f"/api/v1/matching/snapshots/{snapshot_id}/records")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total"] == 0
        assert body["items"] == []
    finally:
        _cleanup(snapshot_id, list(seed["job_ids"]))


def test_unknown_snapshot_404(client, authed_user):
    res = client.get("/api/v1/matching/snapshots/99999999/records")
    assert res.status_code == 404


def test_other_users_snapshot_404(client, authed_user):
    uname = f"other_{int(time.time() * 1000)}"
    reg = client.post("/api/v1/auth/register", json={"username": uname, "password": "other123"})
    assert reg.status_code == 201, reg.text
    other_id = int(reg.json()["id"])
    seed = _seed(other_id, with_records=False)
    snapshot_id = int(seed["snapshot_id"])
    try:
        res = client.get(f"/api/v1/matching/snapshots/{snapshot_id}/records")
        assert res.status_code == 404
    finally:
        _cleanup(snapshot_id, list(seed["job_ids"]))
