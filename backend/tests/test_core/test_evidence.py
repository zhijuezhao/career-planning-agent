"""证据池纯函数单测（C 方案 M1，2026-11-17）。

覆盖 v2 §3.2 的每条规则：归一/去重/白名单/上限/挂接校验/引用闭包/补充证据。
这组用例不依赖 LLM 与 DB，是后续抽取/打分/补评三条链路的共同护栏。
"""

from __future__ import annotations

import pytest
from app.core.resume_agent.evidence import (
    MAX_EVIDENCE_ITEMS,
    from_supplement,
    merge_pool,
    normalize_pool,
    pool_ids,
    sort_pool,
    validate_refs,
)
from app.core.resume_agent.schemas import EvidenceItem, SubDimensionScores

_FIVE_LAYERS = {
    "practice": {
        "work_experiences": [
            {"company": "某公司", "position": "实习", "period": "2024.06-2024.11"}
        ],
        "projects": [{"name": "订单模块", "description": "独立开发并上线"}],
    },
    "hard_skills": {"education": {"school": "某大学", "degree": "本科"}},
}


def _item(**kwargs) -> EvidenceItem:
    base = {"id": "p1", "type": "work", "title": "实习", "text": "独立开发订单模块"}
    base.update(kwargs)
    return EvidenceItem.model_validate(base)


# ── 归一 ─────────────────────────────────────────────────────────────────────


def test_type_whitelist_and_supports_filter():
    pool = normalize_pool(
        [
            _item(id="p1", type="weird", supports_dimensions=["专业技术能力", "不存在"]),
        ]
    )
    assert pool[0].type == "other"
    assert pool[0].supports_dimensions == ["专业技术能力"]


def test_skills_deduped_and_stripped():
    pool = normalize_pool([_item(skills=[" Java ", "Java", "", "MySQL"])])
    assert pool[0].skills == ["Java", "MySQL"]


def test_empty_text_is_dropped():
    pool = normalize_pool([_item(text="   "), _item(id="p2", text="有效")])
    assert [item.id for item in pool] == ["p2"]


def test_duplicate_id_keeps_first():
    pool = normalize_pool(
        [_item(id="p1", text="第一条"), _item(id="p1", text="第二条")]
    )
    assert len(pool) == 1
    assert pool[0].text == "第一条"


def test_empty_id_gets_assigned_without_collision():
    pool = normalize_pool(
        [
            _item(id=""),
            _item(id="p2", text="二"),
            _item(id="", text="三"),
        ]
    )
    assert [item.id for item in pool] == ["p1", "p2", "p3"]


def test_bad_shape_is_skipped_not_fatal():
    pool = normalize_pool([{"id": "p1", "text": "ok"}, "not-a-dict", None])  # type: ignore[list-item]
    assert len(pool) == 1


def test_input_items_are_not_mutated():
    original = _item(type="weird", supports_dimensions=["不存在"])
    normalize_pool([original])
    assert original.type == "weird"
    assert original.supports_dimensions == ["不存在"]


def test_pool_cap_keeps_high_coverage_items():
    pool = [
        _item(id=f"p{i}", text=f"t{i}", supports_dimensions=[])
        for i in range(1, MAX_EVIDENCE_ITEMS + 6)
    ]
    # 最后一条覆盖全部六维，必须被保留
    pool[-1].supports_dimensions = [
        "专业技术能力",
        "实践经验背景",
        "通用软素质",
        "职业匹配度",
        "成长潜力",
        "基础资质条件",
    ]
    result = normalize_pool(pool)
    assert len(result) == MAX_EVIDENCE_ITEMS
    # 覆盖六维的那条必须保留（顺序按原始顺序 → 它在最后）
    assert result[-1].id == pool[-1].id
    assert len(result[-1].supports_dimensions) == 6


# ── source_layer 挂接 ────────────────────────────────────────────────────────


def test_source_layer_kept_when_target_has_content():
    pool = normalize_pool(
        [_item(source_layer="practice.work_experiences[0]")], five_layers=_FIVE_LAYERS
    )
    assert pool[0].source_layer == "practice.work_experiences[0]"


def test_source_layer_cleared_when_target_empty_or_missing():
    pool = normalize_pool(
        [
            _item(id="p1", source_layer="practice.work_experiences[9]"),
            _item(id="p2", source_layer="practice.campus_experiences[0]"),
            _item(id="p3", source_layer="不存在.字段"),
        ],
        five_layers=_FIVE_LAYERS,
    )
    assert all(item.source_layer is None for item in pool)


def test_source_layer_not_checked_without_five_layers():
    pool = normalize_pool([_item(source_layer="whatever.path")])
    assert pool[0].source_layer == "whatever.path"


# ── 排序 ─────────────────────────────────────────────────────────────────────


def test_sort_pool_is_natural_and_stable():
    pool = [_item(id="p10"), _item(id="p2"), _item(id="supp:成长潜力:1"), _item(id="p1")]
    assert [item.id for item in sort_pool(pool)] == [
        "p1",
        "p2",
        "p10",
        "supp:成长潜力:1",
    ]


# ── 合并（补评）─────────────────────────────────────────────────────────────


def test_merge_pool_dedupes_and_does_not_mutate():
    base = [_item(id="p1", text="旧")]
    incoming = [_item(id="p1", text="重复"), _item(id="supp:通用软素质:1", text="补充")]
    merged = merge_pool(base, incoming)
    assert [item.id for item in merged] == ["p1", "supp:通用软素质:1"]
    assert base[0].text == "旧"


# ── 补充证据 ─────────────────────────────────────────────────────────────────


def test_from_supplement_builds_citable_evidence():
    item = from_supplement("实践经验背景", {"entries": [{"name": "订单模块"}]}, round_no=2)
    assert item.id == "supp:实践经验背景:2"
    assert item.source == "user_supplement"
    assert item.supports_dimensions == ["实践经验背景"]
    assert item.type == "work"
    assert "订单模块" in item.text
    assert item.source_layer is None


def test_from_supplement_falls_back_when_payload_empty():
    item = from_supplement("成长潜力", {}, round_no=1)
    assert item.text
    assert item.type == "course"


def test_from_supplement_rejects_unknown_dimension():
    with pytest.raises(ValueError):
        from_supplement("不存在的维度", {"tags": ["x"]}, round_no=1)


def test_from_supplement_truncates_long_text():
    item = from_supplement("专业技术能力", {"tags": ["A" * 500]}, round_no=1)
    assert len(item.text) <= 200


# ── 引用闭包 ─────────────────────────────────────────────────────────────────


def test_validate_refs_ok_case():
    pool = [_item(id="p1", supports_dimensions=["专业技术能力"])]
    dims = {"专业技术能力": SubDimensionScores(score=6.0, evidence_refs=["p1"])}
    report = validate_refs(dims, pool)
    assert report.ok
    assert report.label_mismatch == {}


def test_validate_refs_missing_refs():
    dims = {"专业技术能力": SubDimensionScores(score=6.0)}
    report = validate_refs(dims, [])
    assert not report.ok
    assert report.violations[0].kind == "missing_refs"
    assert report.offending_dimensions == ["专业技术能力"]


def test_validate_refs_unknown_refs():
    dims = {"专业技术能力": SubDimensionScores(score=6.0, evidence_refs=["p404"])}
    report = validate_refs(dims, [_item(id="p1")])
    assert not report.ok
    assert report.violations[0].kind == "unknown_refs"
    assert "p404" in report.violations[0].detail


def test_validate_refs_without_score_is_violation():
    dims = {"专业技术能力": SubDimensionScores(score=None, evidence_refs=["p1"])}
    report = validate_refs(dims, [_item(id="p1")])
    assert not report.ok
    assert report.violations[0].kind == "refs_without_score"


def test_label_mismatch_is_soft_only():
    pool = [_item(id="p1", supports_dimensions=["成长潜力"])]
    dims = {"专业技术能力": SubDimensionScores(score=6.0, evidence_refs=["p1"])}
    report = validate_refs(dims, pool)
    assert report.ok  # 标签不匹配不改判定
    assert report.label_mismatch == {"专业技术能力": ["p1"]}


def test_none_dimensions_are_ignored():
    dims = {"专业技术能力": None, "实践经验背景": SubDimensionScores(score=6.0, evidence_refs=["p1"])}
    pool = [_item(id="p1", supports_dimensions=["实践经验背景"])]
    assert validate_refs(dims, pool).ok


def test_pool_ids_skips_empty_ids():
    assert pool_ids([_item(id=""), _item(id="p1")]) == {"p1"}
