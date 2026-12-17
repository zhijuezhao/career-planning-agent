"""Task 5: match_user_to_jobs reads snapshot embedding + frozen six-dim scores.

Offline (no DB): 打分阶段**批量取岗位行 / 权重 / 父岗位标题**，查询次数与命中数无关：
搜索(1) + 岗位族(1) + 批量岗位行(1) + 批量权重(1)。
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app.core.matching import job_matcher, match_user_to_jobs
from app.domain.models.profile_snapshot import ProfileSnapshot


def _job_profile(
    job_id: int = 10,
    *,
    title: str | None = None,
    industry: str = "技术研发岗",
    portrait: dict | None = None,
):
    return SimpleNamespace(
        id=job_id,
        title=title if title is not None else f"岗位{job_id}",
        industry=industry,
        requirement_intensity=portrait if portrait is not None else {"专业技术能力": 5.0},
        aggregate_card=None,
        portrait_meta={},
        hard_skills={},
        source_data_ids=None,
        family_id=None,
        parent_id=None,
        node_type="specialty",
    )


def _weight_row(category: str = "技术研发岗", dimension: str = "专业技术能力", weight: float = 1.0):
    return SimpleNamespace(job_category=category, top_dimension=dimension, weight=weight)


def _result_obj(*, all_items=None, scalar_items=None):
    result = MagicMock()
    result.all.return_value = all_items if all_items is not None else []
    result.scalars.return_value.all.return_value = scalar_items if scalar_items is not None else []
    return result


#: 一个"像真的" embedding：1024 维、取值有区分度。
#:
#: ⚠️ 这里**不能**再用 `[0.1] * 1024` 这种常数占位向量：2026-10-24 起
#: `_has_usable_vector()` 会把常数向量判定为退化（生产上它代表 embedding 服务失败），
#: 直接跳过向量召回 → 本文件的用例会全部落空。真实 embedding 的 distinct 取值约 960。
def _realistic_vector(seed: float = 0.1) -> list[float]:
    return [((index * 37) % 101) / 101.0 * seed for index in range(1024)]


def _snap(dims=None, embedding=None, sid=1, uid=1, pid=1):
    return ProfileSnapshot(
        id=sid,
        user_id=uid,
        profile_id=pid,
        embedding=embedding if embedding is not None else _realistic_vector(),
        six_dim_scores_json=dims if dims is not None else {"专业技术能力": 4.0, "团队协作": 3.5},
        form_raw_json={},
        five_layers_json={},
    )


@pytest.mark.asyncio
async def test_match_uses_snapshot_embedding_and_frozen_scores():
    snap = _snap()
    mock_session = AsyncMock()

    # Call 1: vector search -> one job hit.
    hit = MagicMock(job_profile_id=10, content="x")
    search_result = _result_obj(all_items=[(hit, 0.2)])
    # Call 2: 岗位二级树：打分前读一次全量岗位族
    families_result = _result_obj(scalar_items=[])
    # Call 3: 批量岗位行（含 requirement_intensity 六维画像）
    profiles_result = _result_obj(
        scalar_items=[_job_profile(10, portrait={"专业技术能力": 5.0})]
    )
    # Call 4: 批量维度权重（按行业一次取回）
    weights_result = _result_obj(scalar_items=[_weight_row()])

    mock_session.execute = AsyncMock(
        side_effect=[search_result, families_result, profiles_result, weights_result]
    )

    results = await match_user_to_jobs(1, snap, top_k=5, session=mock_session)

    assert len(results) == 1
    assert results[0]["job_profile_id"] == 10
    assert results[0]["distance"] == 0.2
    assert "match_score" in results[0]
    analysis = results[0]["analysis"]
    assert "vector_similarity" in analysis
    # Frozen scores flow into the dimension-matches analysis.
    assert analysis["dimension_matches"]["专业技术能力"]["user_score"] == 4.0
    assert analysis["dimension_matches"]["专业技术能力"]["job_score"] == 5.0


@pytest.mark.asyncio
async def test_match_weights_follow_job_industry():
    """R-5.1: each candidate's weights come from ITS OWN industry."""
    snap = _snap(dims={"专业技术能力": 4.0})
    mock_session = AsyncMock()

    hit = MagicMock(job_profile_id=10, content="x")
    search_result = _result_obj(all_items=[(hit, 0.3)])
    families_result = _result_obj(scalar_items=[])
    profiles_result = _result_obj(
        scalar_items=[_job_profile(10, industry="互联网", portrait={"专业技术能力": 4.0})]
    )
    weights_result = _result_obj(scalar_items=[_weight_row(category="互联网", weight=0.7)])

    mock_session.execute = AsyncMock(
        side_effect=[search_result, families_result, profiles_result, weights_result]
    )

    results = await match_user_to_jobs(1, snap, top_k=5, session=mock_session)

    assert len(results) == 1
    assert results[0]["analysis"]["weights_used"]["专业技术能力"] == 0.7


@pytest.mark.asyncio
async def test_score_hits_query_count_is_constant_regardless_of_hit_count():
    """性能回归：N 条命中只查 3 次库（岗位族 + 批量岗位行 + 批量权重），不再 3N 次。"""
    snap = _snap()
    hits = [{"job_profile_id": i, "distance": 0.2} for i in range(1, 201)]
    job_ids = [hit["job_profile_id"] for hit in hits]
    profiles = [
        SimpleNamespace(
            id=job_id,
            title=f"岗位{job_id}",
            industry="技术研发岗",
            requirement_intensity={"专业技术能力": 4.0},
            aggregate_card=None,
            portrait_meta={},
            hard_skills={},
            source_data_ids=None,
            family_id=None,
            parent_id=None,
            node_type="specialty",
        )
        for job_id in job_ids
    ]
    for hit_count in (10, 200):
        mock_session = AsyncMock()
        mock_session.execute = AsyncMock(
            side_effect=[
                _result_obj(scalar_items=[]),  # 岗位族
                _result_obj(scalar_items=profiles),  # 批量岗位行
                _result_obj(scalar_items=[_weight_row()]),  # 批量权重
            ]
        )
        results, failures = await job_matcher._score_hits(
            snap, hits[:hit_count], mock_session, top_k=hit_count
        )
        assert len(results) == hit_count
        assert failures == []
        assert mock_session.execute.await_count == 3, (
            f"{hit_count} 条命中只应有 3 次查询（实际 {mock_session.execute.await_count}）"
        )


@pytest.mark.asyncio
async def test_rule_only_queries_do_not_grow_with_job_count(monkeypatch):
    """性能回归：rule_only 兜底原先每个岗位查 2 次（六维 + 权重），200 个岗位 = 401 次查询；
    现在固定 3 次（岗位族 + 岗位列表 + 权重），提速约 133 倍。"""
    monkeypatch.setattr(job_matcher, "RULE_ONLY_SCAN_LIMIT", 500)
    snap = _snap()
    jobs = [
        SimpleNamespace(
            id=i,
            title=f"岗位{i}",
            industry="技术研发岗",
            requirement_intensity={"专业技术能力": 4.0},
            aggregate_card=None,
            portrait_meta={},
            hard_skills={},
            source_data_ids=None,
            family_id=None,
            parent_id=None,
            node_type="specialty",
        )
        for i in range(1, 201)
    ]
    mock_session = AsyncMock()
    mock_session.execute = AsyncMock(
        side_effect=[
            _result_obj(scalar_items=[]),  # 岗位族
            _result_obj(scalar_items=jobs),  # 岗位列表
            _result_obj(scalar_items=[_weight_row()]),  # 批量权重
        ]
    )

    results = await job_matcher._rule_only_results(snap, top_k=500, session=mock_session)

    assert len(results) == 200
    assert mock_session.execute.await_count == 3, (
        f"200 个岗位只应有 3 次查询（实际 {mock_session.execute.await_count}）"
    )


@pytest.mark.asyncio
async def test_search_uses_snapshot_embedding_not_topk_times_three():
    """match_user_to_jobs searches by snapshot.embedding with top_k passed through (R-5.3)."""
    vec = _realistic_vector(seed=0.42)
    snap = _snap(embedding=vec)
    mock_session = AsyncMock()

    with patch("app.core.matching.job_matcher.search_jobs_by_vector", new_callable=AsyncMock) as m:
        # No hits -> loop body never runs.
        m.return_value = []
        results = await match_user_to_jobs(1, snap, top_k=5, session=mock_session)
        assert results == []
        args, kwargs = m.call_args
        assert args[0] == vec
        assert kwargs["top_k"] == 5
        assert kwargs["session"] is mock_session


@pytest.mark.asyncio
async def test_zero_embedding_returns_empty():
    """R-5.6: an all-zero 1024-vector is treated as no-match (no NaN ranking)."""
    snap = _snap(embedding=[0.0] * 1024)
    mock_session = AsyncMock()

    results = await match_user_to_jobs(1, snap, top_k=5, session=mock_session)

    assert results == []
    assert not mock_session.execute.called
