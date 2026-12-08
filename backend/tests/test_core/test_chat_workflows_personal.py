"""「我的」类 L1 工作流（`my_snapshot` / `my_matches`）—— #13，2026-10-22。

真实 dev DB；数据用 `l1p_<ts>_*` 前缀的用户 / 岗位 / 快照，跑完精确清理。
重点守住：
* 没有画像/没有匹配结果时**如实说没有**，不编数据；
* 雷达图缺维留 `None`（不能拿 0 顶，0 会被读成"这一维极差"）；
* `my_matches` **只读**既有明细，绝不触发新的匹配运行。
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from app.core.chat.viz import is_valid_viz
from app.core.chat.workflows import WorkflowContext, my_matches, my_snapshot
from app.core.resume_agent.schemas import TOP_DIMENSIONS
from app.domain.models.job import JobProfile
from app.domain.models.match_record import JobMatchRecord
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.models.student_profile import StudentProfile
from app.domain.models.user import User
from app.domain.services.match_record_service import get_snapshot_match_records, save_match_run
from sqlalchemy import delete, select, text
from tests.conftest import test_session_factory

_ts = int(time.time())
_PREFIX = f"l1p_{_ts}"


async def _cleanup() -> None:
    async with test_session_factory() as session:
        snapshot_ids = list(
            (
                await session.execute(
                    select(ProfileSnapshot.id).where(ProfileSnapshot.description == _PREFIX)
                )
            )
            .scalars()
            .all()
        )
        if snapshot_ids:
            await session.execute(
                delete(JobMatchRecord).where(JobMatchRecord.profile_snapshot_id.in_(snapshot_ids))
            )
            await session.execute(
                delete(ProfileSnapshot).where(ProfileSnapshot.id.in_(snapshot_ids))
            )
        await session.execute(
            text(
                "DELETE FROM student_profiles WHERE user_id IN "
                "(SELECT id FROM users WHERE username LIKE :p)"
            ),
            {"p": f"{_PREFIX}%"},
        )
        await session.execute(text("DELETE FROM users WHERE username LIKE :p"), {"p": f"{_PREFIX}%"})
        await session.execute(
            text("DELETE FROM job_profiles WHERE title LIKE :p"), {"p": f"{_PREFIX}%"}
        )
        await session.commit()


@pytest.fixture(autouse=True)
def clean_rows():
    asyncio.run(_cleanup())
    yield
    asyncio.run(_cleanup())


async def _make_user(session) -> int:
    user = User(
        username=f"{_PREFIX}_{uuid.uuid4().hex[:8]}",
        password_hash="not-a-real-hash",
        role="student",
        status=1,
    )
    session.add(user)
    await session.flush()
    session.add(StudentProfile(user_id=user.id, resume_form={}))
    await session.flush()
    return user.id


async def _make_snapshot(session, *, scores: dict | None = None) -> ProfileSnapshot:
    user_id = await _make_user(session)
    snap = ProfileSnapshot(
        user_id=user_id,
        profile_id=user_id,
        form_raw_json={"seeded": True},
        five_layers_json={},
        six_dim_scores_json=scores if scores is not None else {},
        embedding=[0.0] * 1024,
        serial_no=uuid.uuid4(),
        description=_PREFIX,
    )
    session.add(snap)
    await session.flush()
    return snap


async def _make_job(session, name: str) -> JobProfile:
    # 岗位名有 (title_key, level) 唯一约束 → 同一用例里建两次必须换名字
    job = JobProfile(title=f"{_PREFIX}_{uuid.uuid4().hex[:6]}_{name}", industry="互联网")
    session.add(job)
    await session.flush()
    return job


def _ctx(user_id: int, params: dict | None = None) -> WorkflowContext:
    return WorkflowContext(params=params or {}, user_id=user_id)


class TestMySnapshot:
    def test_renders_radar_with_sources(self):
        async def _run():
            async with test_session_factory() as session:
                strong, weak = TOP_DIMENSIONS[0], TOP_DIMENSIONS[1]
                snap = await _make_snapshot(
                    session, scores={strong: 4.5, weak: 2.0}
                )
                result = await my_snapshot(session, _ctx(snap.user_id))
                await session.commit()
                return snap, result

        snap, result = asyncio.run(_run())

        assert len(result.viz) == 1
        viz = result.viz[0]
        assert is_valid_viz(viz)
        assert viz["kind"] == "radar"
        assert viz["title"] == "你的六维能力画像"

        radar = viz["option"]["radar"]
        assert [item["name"] for item in radar["indicator"]] == list(TOP_DIMENSIONS)
        values = viz["option"]["series"][0]["data"][0]["value"]
        assert len(values) == len(TOP_DIMENSIONS)
        # 只有前两维有分 → 其余必须是 None（不能用 0 顶）
        assert values[0] == 4.5
        assert values[1] == 2.0
        assert all(value is None for value in values[2:])

        assert f"#{snap.id}" in result.text
        assert "4.5/5" in result.text
        assert result.sources == [{"kind": "snapshot", "id": snap.id}]

    def test_without_snapshot_says_so_and_has_no_viz(self):
        async def _run():
            async with test_session_factory() as session:
                user_id = await _make_user(session)
                result = await my_snapshot(session, _ctx(user_id))
                await session.commit()
                return result

        result = asyncio.run(_run())
        assert "还没有能力画像" in result.text
        assert result.viz == []
        assert result.sources == []

    def test_snapshot_without_scores_is_honest(self):
        async def _run():
            async with test_session_factory() as session:
                snap = await _make_snapshot(session, scores={})
                result = await my_snapshot(session, _ctx(snap.user_id))
                await session.commit()
                return result

        result = asyncio.run(_run())
        assert "还没有六维分数" in result.text
        # 仍然出图（全 None），但不编分数
        assert result.viz[0]["option"]["series"][0]["data"][0]["value"] == [None] * len(
            TOP_DIMENSIONS
        )


class TestMyMatches:
    def _seed_with_records(self, *, limit: int | None = None):
        async def _run():
            async with test_session_factory() as session:
                snap = await _make_snapshot(session, scores={TOP_DIMENSIONS[0]: 4.0})
                job_a = await _make_job(session, "岗位A")
                job_b = await _make_job(session, "岗位B")
                await save_match_run(
                    session,
                    snapshot_id=snap.id,
                    results=[
                        {"job_profile_id": job_a.id, "match_score": 0.9, "distance": 0.1},
                        {"job_profile_id": job_b.id, "match_score": 0.7, "distance": 0.3},
                    ],
                    failures=[{"job_profile_id": job_b.id, "error": "boom"}],
                )
                params = {} if limit is None else {"limit": limit}
                result = await my_matches(session, _ctx(snap.user_id, params))
                records = await get_snapshot_match_records(session, snapshot_id=snap.id)
                await session.commit()
                return snap, job_a, job_b, result, records

        return asyncio.run(_run())

    def test_lists_ranked_rows_with_sources(self):
        snap, job_a, job_b, result, _ = self._seed_with_records()

        assert len(result.viz) == 1
        table = result.viz[0]
        assert is_valid_viz(table)
        assert table["kind"] == "table"
        assert table["columns"] == ["排名", "岗位", "匹配分"]
        assert table["rows"] == [
            [1, job_a.title, 90.0],
            [2, job_b.title, 70.0],
        ]
        assert result.sources == [
            {"kind": "job", "id": job_a.id, "title": job_a.title},
            {"kind": "job", "id": job_b.id, "title": job_b.title},
        ]
        assert f"#{snap.id}" in result.text

    def test_failed_rows_are_excluded(self):
        """`status='failed'` 的行 rank=0、score 为空，混进榜里只会让排名看起来错乱。"""
        _, _, _, _, records = self._seed_with_records()
        assert [item["rank"] for item in records] == [1, 2]
        assert all(item["score"] is not None for item in records)

    def test_limit_is_clamped(self):
        _, _, _, result, _ = self._seed_with_records(limit=1)
        assert len(result.viz[0]["rows"]) == 1

        _, _, _, dirty, _ = self._seed_with_records(limit="abc")
        assert len(dirty.viz[0]["rows"]) == 2  # 脏输入退回默认值，不抛错

    def test_snapshot_without_records_points_to_match_page(self):
        async def _run():
            async with test_session_factory() as session:
                snap = await _make_snapshot(session)
                result = await my_matches(session, _ctx(snap.user_id))
                await session.commit()
                return result

        result = asyncio.run(_run())
        assert "还没有匹配结果" in result.text
        assert "开始匹配" in result.text
        assert result.viz == []
        assert result.sources and result.sources[0]["kind"] == "snapshot"

    def test_without_snapshot_says_so(self):
        async def _run():
            async with test_session_factory() as session:
                user_id = await _make_user(session)
                result = await my_matches(session, _ctx(user_id))
                await session.commit()
                return result

        result = asyncio.run(_run())
        assert "还没有能力画像" in result.text
        assert result.viz == []
