"""补评证据链路测试（C 方案 M3，2026-11-17）。

核心不变式：补评产生的分数**必须带证据**（`user_supplement` 条目），
否则「有分必有证据」在补充面板这条路上就破了。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from app.core.resume_agent.schemas import SubDimensionScores
from app.core.resume_agent.supplement import apply_rescores, rescore_dimensions


def _parsed_data() -> dict:
    return {
        "dimension_scoring": {
            "dimensions": {
                "专业技术能力": {"score": 6.0, "sub_dimensions": {}},
            }
        },
        "evidence_pool": [
            {
                "id": "p1",
                "type": "work",
                "text": "旧证据",
                "supports_dimensions": ["专业技术能力"],
            }
        ],
    }


def _fake_scores(dim: str, evidence_id: str) -> dict:
    return {
        dim: SubDimensionScores(
            score=7.0,
            sub_dimensions={},
            evidence_refs=[evidence_id],
            snippet="自学并做了项目",
            reason="对照 7 分锚点",
            model="deepseek",
        )
    }


async def test_rescore_adds_user_supplement_evidence():
    parsed = _parsed_data()
    fake = AsyncMock(return_value=_fake_scores("成长潜力", "supp:成长潜力:1"))

    with patch("app.core.resume_agent.supplement.score_dimensions", new=fake):
        scores = await rescore_dimensions(
            ["成长潜力"], parsed, {"成长潜力": {"evidence": ["自学 Rust 并做了 CLI"]}}
        )

    ids = [item["id"] for item in parsed["evidence_pool"]]
    assert "supp:成长潜力:1" in ids
    supp = next(item for item in parsed["evidence_pool"] if item["id"] == "supp:成长潜力:1")
    assert supp["source"] == "user_supplement"
    assert supp["supports_dimensions"] == ["成长潜力"]

    assert scores["成长潜力"]["score"] == 7.0
    assert scores["成长潜力"]["evidence_refs"] == ["supp:成长潜力:1"]
    assert scores["成长潜力"]["status"] == "ok"

    # 传给打分器的池里必须包含刚造的证据（打分时才能引用）
    passed_pool = fake.await_args.kwargs["evidence_pool"]
    assert any(item.id == "supp:成长潜力:1" for item in passed_pool)


async def test_rescore_next_round_increments():
    parsed = _parsed_data()
    parsed["evidence_pool"].append(
        {
            "id": "supp:成长潜力:1",
            "type": "course",
            "text": "上一轮补充",
            "supports_dimensions": ["成长潜力"],
            "source": "user_supplement",
        }
    )
    fake = AsyncMock(return_value=_fake_scores("成长潜力", "supp:成长潜力:2"))

    with patch("app.core.resume_agent.supplement.score_dimensions", new=fake):
        await rescore_dimensions(
            ["成长潜力"], parsed, {"成长潜力": {"evidence": ["第二轮补充"]}}
        )

    ids = [item["id"] for item in parsed["evidence_pool"]]
    assert "supp:成长潜力:2" in ids
    assert "supp:成长潜力:1" in ids


async def test_rescore_unknown_dimension_is_ignored():
    parsed = _parsed_data()
    fake = AsyncMock(return_value={})
    with patch("app.core.resume_agent.supplement.score_dimensions", new=fake):
        scores = await rescore_dimensions(["不存在"], parsed, {"不存在": {"tags": ["x"]}})
    assert scores == {}
    fake.assert_not_awaited()


def test_apply_rescores_writes_evidence_fields_and_total():
    merged = apply_rescores(
        _parsed_data(),
        {
            "成长潜力": {
                "score": 7.0,
                "sub_dimensions": {},
                "evidence_refs": ["supp:成长潜力:1"],
                "snippet": "自学并做了项目",
                "reason": "对照 7 分锚点",
                "status": "ok",
                "model": "deepseek",
            }
        },
    )
    dims = merged["dimension_scoring"]["dimensions"]
    block = dims["成长潜力"]
    assert block["evidence_refs"] == ["supp:成长潜力:1"]
    assert block["status"] == "ok"
    assert block["model"] == "deepseek"
    # 其它维原值不动；总分按非空均值重算
    assert dims["专业技术能力"]["score"] == 6.0
    assert merged["dimension_scoring"]["total_dim_score"] == 6.5


def test_apply_rescores_none_marks_failed():
    merged = apply_rescores(_parsed_data(), {"成长潜力": None})
    block = merged["dimension_scoring"]["dimensions"]["成长潜力"]
    assert block["score"] is None
    assert block["status"] == "failed"
    assert block["evidence_refs"] == []
