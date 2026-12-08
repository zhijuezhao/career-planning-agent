"""匹配兜底（2026-10-24）：三级降级 + 落库标记。

## 为什么需要这组测试

主路径有四个会**静默返回 0 结果**的口子（零向量 / 岗位向量缺失 / 距离阈值过严 / 打分全失败）。
兜底的意义是"永远给学生一个可解释的结果"，所以这里必须钉死：

1. 正常命中时**不许**盖兜底标记（不能把正常结果说成降级）；
2. 三级兜底**按顺序**降级，命中即停，且说清用的是哪一级；
3. `rule_only` 只认**真有画像/技能依据**的岗位，不许拿"没要求=满分"凑数；
4. 兜底结果同样落库，并且 `analysis.fallback` 能被链路末端读到（否则前端无从提示）。

真实 dev DB；数据用 `fb_<ts>_*` 前缀，跑完精确清理。
"""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from app.core.dimensions.rubrics import RUBRIC_VERSION
from app.core.matching import job_matcher
from app.core.matching.job_matcher import (
    FALLBACK_CATALOG,
    FALLBACK_RELAXED_DISTANCE,
    FALLBACK_RULE_ONLY,
    NO_VECTOR_DISTANCE,
    match_user_to_jobs_with_fallback,
)
from app.core.resume_agent.schemas import TOP_DIMENSIONS
from app.domain.models.job import JobProfile
from app.domain.models.match_record import JobMatchRecord
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.models.student_profile import StudentProfile
from app.domain.models.user import User
from app.domain.models.vector import JobMatchEmbedding
from app.domain.services.matching_service import run_matching
from sqlalchemy import delete, select, text
from tests.conftest import test_session_factory

_ts = int(time.time())
_PREFIX = f"fb_{_ts}"
DIM_A, DIM_B = TOP_DIMENSIONS[0], TOP_DIMENSIONS[1]


def _unit_vector(index: int) -> list[float]:
    """第 index 维为 1 的单位基向量（1024 维，pgvector 列宽）。"""
    vector = [0.0] * 1024
    vector[index] = 1.0
    return vector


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

        job_ids = list(
            (
                await session.execute(
                    select(JobProfile.id).where(JobProfile.title.like(f"{_PREFIX}%"))
                )
            )
            .scalars()
            .all()
        )
        if job_ids:
            await session.execute(
                delete(JobMatchEmbedding).where(JobMatchEmbedding.job_profile_id.in_(job_ids))
            )
            await session.execute(delete(JobProfile).where(JobProfile.id.in_(job_ids)))

        await session.execute(
            text(
                "DELETE FROM student_profiles WHERE user_id IN "
                "(SELECT id FROM users WHERE username LIKE :p)"
            ),
            {"p": f"{_PREFIX}%"},
        )
        await session.execute(text("DELETE FROM users WHERE username LIKE :p"), {"p": f"{_PREFIX}%"})
        await session.commit()


@pytest.fixture(autouse=True)
def clean_rows():
    asyncio.run(_cleanup())
    yield
    asyncio.run(_cleanup())


async def _make_snapshot(session, *, vector: list[float], dims: dict | None = None) -> ProfileSnapshot:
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

    snap = ProfileSnapshot(
        user_id=user.id,
        profile_id=user.id,
        form_raw_json={"seeded": True},
        five_layers_json={"hard_skills": {"tags": ["Python"]}},
        six_dim_scores_json=dims if dims is not None else {DIM_A: 4.0, DIM_B: 3.0},
        embedding=vector,
        serial_no=uuid.uuid4(),
        description=_PREFIX,
        # 2026-10-25 十分制：生产快照由 snapshot_service 写入量表版本，
        # 夹具也必须写 —— 否则严格模式会把"夹具快照(None) vs 已迁移岗位画像(已打版本)"
        # 判成量程不一致而拒绝整轮（曾导致 relaxed 兜底用例假失败）。
        rubric_version=RUBRIC_VERSION,
    )
    session.add(snap)
    await session.flush()
    return snap


async def _make_job(session, name: str, *, portrait: dict | None = None) -> JobProfile:
    job = JobProfile(
        title=f"{_PREFIX}_{uuid.uuid4().hex[:6]}_{name}",
        industry="互联网",
        requirement_intensity=portrait,
    )
    session.add(job)
    await session.flush()
    return job


async def _embed(session, job_id: int, vector: list[float]) -> None:
    session.add(JobMatchEmbedding(job_profile_id=job_id, content="seeded", embedding=vector))
    await session.flush()


class TestMainPathUnaffected:
    def test_exact_hit_is_not_marked_as_fallback(self):
        """正常命中时 **不许** 盖兜底标记（否则前端会把正常结果说成降级）。"""

        async def _run():
            async with test_session_factory() as session:
                snap = await _make_snapshot(session, vector=_unit_vector(0))
                job = await _make_job(session, "命中", portrait={DIM_A: 4.0})
                await _embed(session, job.id, _unit_vector(0))
                results, _failures, fallback = await match_user_to_jobs_with_fallback(
                    snap.user_id, snap, top_k=5, max_distance=0.65, session=session
                )
                await session.commit()
                return job.id, results, fallback

        job_id, results, fallback = asyncio.run(_run())
        assert fallback is None
        assert results and results[0]["job_profile_id"] == job_id
        assert "fallback" not in results[0]["analysis"]


class TestTier1RelaxedDistance:
    def test_threshold_too_strict_triggers_relaxed(self):
        """距离阈值比实际分布更严 → 去掉阈值重取，并标记 `relaxed_distance`。"""

        async def _run():
            async with test_session_factory() as session:
                snap = await _make_snapshot(session, vector=_unit_vector(0))
                job = await _make_job(session, "远距离", portrait={DIM_A: 4.0})
                await _embed(session, job.id, _unit_vector(0))
                results, _failures, fallback = await match_user_to_jobs_with_fallback(
                    # 负阈值 = 连"距离 0"都不收 → 主路径必然空（只为把主路径逼空，不是真实配置）
                    snap.user_id,
                    snap,
                    top_k=5,
                    max_distance=-1.0,
                    session=session,
                )
                await session.commit()
                return job.id, results, fallback

        job_id, results, fallback = asyncio.run(_run())
        assert fallback == FALLBACK_RELAXED_DISTANCE
        assert results
        # 去掉阈值后，距离 0 的那条必然是第一名（确定性）
        assert results[0]["job_profile_id"] == job_id
        assert results[0]["analysis"]["fallback"] == FALLBACK_RELAXED_DISTANCE
        assert results[0]["analysis"]["fallback_note"]


class TestTier2RuleOnly:
    def test_only_jobs_with_real_evidence_are_used(self, monkeypatch):
        """`rule_only` 只认有画像/技能的岗位：没依据的岗位不能靠"无要求=满分"挤进榜。"""

        monkeypatch.setattr(job_matcher, "RULE_ONLY_SCAN_LIMIT", 100_000)

        async def _run():
            async with test_session_factory() as session:
                snap = await _make_snapshot(session, vector=_unit_vector(7))
                good = await _make_job(session, "有画像", portrait={DIM_A: 4.0, DIM_B: 4.0})
                blank = await _make_job(session, "无画像", portrait=None)
                results = await job_matcher._rule_only_results(snap, top_k=100_000, session=session)
                await session.commit()
                return good.id, blank.id, results

        good_id, blank_id, results = asyncio.run(_run())
        ids = {item["job_profile_id"] for item in results}
        assert good_id in ids
        assert blank_id not in ids
        assert all(item["distance"] == NO_VECTOR_DISTANCE for item in results)

    def test_zero_vector_falls_back_to_rule_only(self, monkeypatch):
        """零向量（embedding 服务失败）→ 跳过向量路，直接走六维/技能兜底。"""

        monkeypatch.setattr(job_matcher, "RULE_ONLY_SCAN_LIMIT", 100_000)

        async def _run():
            async with test_session_factory() as session:
                snap = await _make_snapshot(session, vector=[0.0] * 1024)
                job = await _make_job(session, "兜底岗", portrait={DIM_A: 5.0})
                results, _failures, fallback = await match_user_to_jobs_with_fallback(
                    # top_k 取大值：测试库里还有历史岗位残留，top_k=5 会把新造的岗位挤出榜
                    # （本用例只验证"零向量走哪一级兜底"，不比排序）
                    snap.user_id, snap, top_k=1000, max_distance=0.65, session=session
                )
                await session.commit()
                return job.id, results, fallback

        job_id, results, fallback = asyncio.run(_run())
        assert fallback == FALLBACK_RULE_ONLY
        assert job_id in {item["job_profile_id"] for item in results}
        assert results[0]["analysis"]["vector_similarity"] == 0.0


class TestTier3Catalog:
    def test_catalog_returns_newest_jobs_with_zero_score(self):
        async def _run():
            async with test_session_factory() as session:
                newest = await _make_job(session, "最新岗")
                results = await job_matcher._catalog_results(top_k=3, session=session)
                await session.commit()
                return newest.id, results

        newest_id, results = asyncio.run(_run())
        assert len(results) == 3
        assert results[0]["job_profile_id"] == newest_id  # 按 id 倒序 = 最新入库
        assert all(item["match_score"] == 0.0 for item in results)


class TestFallbackOrder:
    """编排层：严格按 1 → 2 → 3 降级，命中即停。"""

    @staticmethod
    def _canned(job_id: int) -> list[dict]:
        return [
            {
                "job_profile_id": job_id,
                "match_score": 0.1,
                "distance": NO_VECTOR_DISTANCE,
                "analysis": {
                    "vector_similarity": 0.0,
                    "dimension_score": 0.0,
                    "dimension_matches": {},
                    "weights_used": {},
                },
            }
        ]

    def _prepare(self, monkeypatch, *, relaxed, rule_only, catalog, main=()):
        async def _fake_main(*args, **kwargs):
            return list(main), []

        async def _fake_relaxed(*args, **kwargs):
            return list(relaxed)

        async def _fake_rule_only(*args, **kwargs):
            return list(rule_only)

        async def _fake_catalog(*args, **kwargs):
            return list(catalog)

        monkeypatch.setattr(job_matcher, "match_user_to_jobs_detailed", _fake_main)
        monkeypatch.setattr(job_matcher, "_relaxed_distance_results", _fake_relaxed)
        monkeypatch.setattr(job_matcher, "_rule_only_results", _fake_rule_only)
        monkeypatch.setattr(job_matcher, "_catalog_results", _fake_catalog)

    def _snapshot(self, vector: list[float]) -> ProfileSnapshot:
        return ProfileSnapshot(
            user_id=1,
            profile_id=1,
            form_raw_json={},
            five_layers_json={},
            six_dim_scores_json={DIM_A: 4.0},
            embedding=vector,
            serial_no=uuid.uuid4(),
            description=_PREFIX,
        )

    def test_stops_at_first_level_that_yields_results(self, monkeypatch):
        self._prepare(
            monkeypatch, relaxed=[], rule_only=self._canned(2), catalog=self._canned(3)
        )

        async def _run():
            return await match_user_to_jobs_with_fallback(
                1, self._snapshot(_unit_vector(0)), top_k=5, session=object()
            )

        results, _failures, fallback = asyncio.run(_run())
        assert fallback == FALLBACK_RULE_ONLY
        assert results[0]["job_profile_id"] == 2  # 没有跳到 catalog
        assert results[0]["analysis"]["fallback"] == FALLBACK_RULE_ONLY

    def test_catalog_is_last_resort(self, monkeypatch):
        self._prepare(
            monkeypatch, relaxed=[], rule_only=[], catalog=self._canned(9)
        )

        async def _run():
            return await match_user_to_jobs_with_fallback(
                1, self._snapshot(_unit_vector(0)), top_k=5, session=object()
            )

        results, _failures, fallback = asyncio.run(_run())
        assert fallback == FALLBACK_CATALOG
        assert results[0]["analysis"]["fallback"] == FALLBACK_CATALOG

    def test_all_levels_empty_reports_none(self, monkeypatch):
        self._prepare(monkeypatch, relaxed=[], rule_only=[], catalog=[])

        async def _run():
            return await match_user_to_jobs_with_fallback(
                1, self._snapshot(_unit_vector(0)), top_k=5, session=object()
            )

        results, _failures, fallback = asyncio.run(_run())
        assert results == []
        assert fallback is None

    def test_zero_vector_skips_relaxed_level(self, monkeypatch):
        """向量不可用时不该白跑一次向量检索。"""
        called = {"relaxed": False}

        async def _fake_relaxed(*args, **kwargs):
            called["relaxed"] = True
            return []

        self._prepare(monkeypatch, relaxed=[], rule_only=self._canned(5), catalog=[])
        monkeypatch.setattr(job_matcher, "_relaxed_distance_results", _fake_relaxed)

        async def _run():
            return await match_user_to_jobs_with_fallback(
                1, self._snapshot([0.0] * 1024), top_k=5, session=object()
            )

        _results, _failures, fallback = asyncio.run(_run())
        assert fallback == FALLBACK_RULE_ONLY
        assert called["relaxed"] is False


class TestDegenerateVector:
    """2026-10-24 真实事故：`[0.01]*1024` 这种**常数占位向量**不是全零，旧判定会放行。

    结果是拿它去搜 → 与所有岗位距离 ≈1.0 → 主路径 0 命中 → 兜底把噪声当推荐。
    现在用"不同取值个数"识别，直接跳过向量路（走 rule_only / catalog）。
    """

    def test_constant_placeholder_vector_is_not_usable(self):
        snap = ProfileSnapshot(
            user_id=1,
            profile_id=1,
            form_raw_json={},
            five_layers_json={},
            six_dim_scores_json={},
            embedding=[0.01] * 1024,
            serial_no=uuid.uuid4(),
            description=_PREFIX,
        )
        assert job_matcher._has_usable_vector(snap) is False

    def test_real_looking_vector_is_usable(self):
        snap = ProfileSnapshot(
            user_id=1,
            profile_id=1,
            form_raw_json={},
            five_layers_json={},
            six_dim_scores_json={},
            embedding=[(index % 97) / 97 for index in range(1024)],
            serial_no=uuid.uuid4(),
            description=_PREFIX,
        )
        assert job_matcher._has_usable_vector(snap) is True

    def test_placeholder_vector_goes_to_rule_only(self, monkeypatch):
        """占位向量 → 不允许进入 `relaxed_distance` 那一级（那会用噪声）。"""
        called = {"relaxed": False}

        async def _fake_relaxed(*args, **kwargs):
            called["relaxed"] = True
            return []

        self._prepare(monkeypatch, relaxed=[], rule_only=self._canned(7), catalog=[])
        monkeypatch.setattr(job_matcher, "_relaxed_distance_results", _fake_relaxed)
        snap = ProfileSnapshot(
            user_id=1,
            profile_id=1,
            form_raw_json={},
            five_layers_json={},
            six_dim_scores_json={DIM_A: 4.0},
            embedding=[0.01] * 1024,
            serial_no=uuid.uuid4(),
            description=_PREFIX,
        )

        async def _run():
            return await match_user_to_jobs_with_fallback(1, snap, top_k=5, session=object())

        _results, _failures, fallback = asyncio.run(_run())
        assert fallback == FALLBACK_RULE_ONLY
        assert called["relaxed"] is False

    @staticmethod
    def _canned(job_id: int) -> list[dict]:
        return [
            {
                "job_profile_id": job_id,
                "match_score": 0.1,
                "distance": NO_VECTOR_DISTANCE,
                "analysis": {
                    "vector_similarity": 0.0,
                    "dimension_score": 0.0,
                    "dimension_matches": {},
                    "weights_used": {},
                },
            }
        ]

    @staticmethod
    def _prepare(monkeypatch, *, relaxed, rule_only, catalog):
        async def _fake_main(*args, **kwargs):
            return [], []

        async def _fake_relaxed(*args, **kwargs):
            return list(relaxed)

        async def _fake_rule_only(*args, **kwargs):
            return list(rule_only)

        async def _fake_catalog(*args, **kwargs):
            return list(catalog)

        monkeypatch.setattr(job_matcher, "match_user_to_jobs_detailed", _fake_main)
        monkeypatch.setattr(job_matcher, "_relaxed_distance_results", _fake_relaxed)
        monkeypatch.setattr(job_matcher, "_rule_only_results", _fake_rule_only)
        monkeypatch.setattr(job_matcher, "_catalog_results", _fake_catalog)


class TestFallbackPersists:
    def test_run_matching_saves_fallback_rows_with_flag(self, monkeypatch):
        """兜底结果同样落库，且 `analysis.fallback` 能被链路末端读到。"""
        monkeypatch.setattr(job_matcher, "RULE_ONLY_SCAN_LIMIT", 100_000)

        async def _run():
            async with test_session_factory() as session:
                snap = await _make_snapshot(session, vector=[0.0] * 1024)
                job = await _make_job(session, "落库兜底", portrait={DIM_A: 5.0})
                outcome = await run_matching(
                    # 同上：top_k 取大值，避免被历史岗位残留挤出榜
                    snap.user_id, snap, top_k=1000, max_distance=0.65, db=session
                )
                await session.commit()

                rows = (
                    await session.execute(
                        select(JobMatchRecord).where(
                            JobMatchRecord.profile_snapshot_id == snap.id
                        )
                    )
                ).scalars().all()
                return job.id, outcome, rows

        job_id, outcome, rows = asyncio.run(_run())
        assert outcome.fallback == FALLBACK_RULE_ONLY
        assert outcome.items
        assert outcome.records_saved == len(outcome.items)
        assert any(row.job_profile_id == job_id for row in rows)
        assert all((row.analysis or {}).get("fallback") == FALLBACK_RULE_ONLY for row in rows)
