"""单维打分器测试（C 方案 M3，2026-11-17）：离线、假网关。

覆盖：
- 顶层分与子维平均不一致 → 按定义重算（不丢维）；
- 无证据 → status=no_evidence；契约不合规 → 该维 None；
- 仅调用异常重试一次；超时回收；
- 六维并发时单维失败隔离；
- 证据闸门：引用不存在 → 该维 failed；标签不一致只警告。
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from app.core.dimensions.rubrics import DIMENSION_ORDER
from app.core.resume_agent.dimension_scoring import (
    apply_evidence_gate,
    build_dimension_messages,
    repair_top_score,
    score_dimension,
    score_dimensions,
)
from app.core.resume_agent.evidence import validate_refs
from app.core.resume_agent.schemas import EvidenceItem, SubDimensionScores


def _item(stem: str = "p1", supports: list[str] | None = None, text: str = "证据正文") -> EvidenceItem:
    return EvidenceItem(
        id=stem,
        type="work",
        title="实习",
        text=text,
        supports_dimensions=supports or ["专业技术能力"],
    )


def _response(payload: dict) -> SimpleNamespace:
    return SimpleNamespace(
        content=json.dumps(payload, ensure_ascii=False),
        response_metadata={"model": "deepseek"},
    )


def _gateway(ainvoke) -> SimpleNamespace:
    return SimpleNamespace(ainvoke=ainvoke)


def _patch_gateway(ainvoke):
    return patch(
        "app.core.resume_agent.dimension_scoring.get_llm_gateway",
        return_value=_gateway(ainvoke),
    )


_GOOD = {
    "dim": "专业技术能力",
    "score": 6.3,
    "sub_dimensions": {"核心专业技能": 6.2, "工具与技术栈": 6.4},
    "evidence_refs": ["p1"],
    "snippet": "独立开发订单模块",
    "reason": "对照 6 分锚点",
}


# ── 顶层分修复 ────────────────────────────────────────────────────────────────


def test_repair_top_score_rounding_mismatch():
    data = {"score": 7.0, "sub_dimensions": {"a": 6.8, "b": 6.8}}
    assert repair_top_score(data)["score"] == 6.8


def test_repair_top_score_noop_within_tolerance():
    data = {"score": 7.0, "sub_dimensions": {"a": 6.9, "b": 7.1}}
    assert repair_top_score(data)["score"] == 7.0


def test_repair_top_score_noop_when_no_subs():
    data = {"score": 7.0, "sub_dimensions": {}}
    assert repair_top_score(data)["score"] == 7.0


# ── 单维打分 ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_score_dimension_returns_evidence_block():
    with _patch_gateway(AsyncMock(return_value=_response(_GOOD))):
        block = await score_dimension(
            "专业技术能力", evidence_pool=[_item()], profile_text="画像概要"
        )

    assert block is not None
    assert block.score == 6.3
    assert block.evidence_refs == ["p1"]
    assert block.snippet == "独立开发订单模块"
    assert block.status == "ok"
    assert block.model == "deepseek"


@pytest.mark.asyncio
async def test_null_score_marks_no_evidence():
    payload = {"score": None, "sub_dimensions": {}, "evidence_refs": []}
    with _patch_gateway(AsyncMock(return_value=_response(payload))):
        block = await score_dimension(
            "成长潜力", evidence_pool=[], profile_text=""
        )

    assert block is not None
    assert block.score is None
    assert block.status == "no_evidence"


@pytest.mark.asyncio
async def test_contract_violation_returns_none_and_does_not_retry():
    bad = dict(_GOOD, score=11.0)
    ainvoke = AsyncMock(return_value=_response(bad))
    with _patch_gateway(ainvoke):
        block = await score_dimension(
            "专业技术能力", evidence_pool=[_item()], profile_text=""
        )

    assert block is None
    assert ainvoke.await_count == 1  # 契约错误不重试（重试不会变好）


@pytest.mark.asyncio
async def test_call_failure_retries_once():
    ainvoke = AsyncMock(side_effect=[RuntimeError("gateway down"), _response(_GOOD)])
    with _patch_gateway(ainvoke):
        block = await score_dimension(
            "专业技术能力", evidence_pool=[_item()], profile_text=""
        )

    assert block is not None and block.score == 6.3
    assert ainvoke.await_count == 2


@pytest.mark.asyncio
async def test_call_failure_twice_returns_none():
    ainvoke = AsyncMock(side_effect=[RuntimeError("down"), RuntimeError("down")])
    with _patch_gateway(ainvoke):
        block = await score_dimension(
            "专业技术能力", evidence_pool=[_item()], profile_text=""
        )

    assert block is None
    assert ainvoke.await_count == 2


@pytest.mark.asyncio
async def test_timeout_returns_none():
    async def slow(*args, **kwargs):
        await asyncio.sleep(0.2)
        return _response(_GOOD)

    with _patch_gateway(slow):
        block = await score_dimension(
            "专业技术能力", evidence_pool=[_item()], profile_text="", timeout=0.01
        )

    assert block is None


@pytest.mark.asyncio
async def test_one_dimension_failure_does_not_affect_others():
    all_dims = list(DIMENSION_ORDER)
    pool = [_item(supports=all_dims)]

    async def fake_ainvoke(messages, **kwargs):
        if "本次只评维度：成长潜力" in messages[1]["content"]:
            raise RuntimeError("boom")
        return _response(
            {"score": 6.0, "sub_dimensions": {}, "evidence_refs": ["p1"], "reason": "r"}
        )

    with _patch_gateway(fake_ainvoke):
        scores = await score_dimensions(
            all_dims, evidence_pool=pool, profile_text=""
        )

    assert scores["成长潜力"] is None
    assert all(
        scores[dim] is not None and scores[dim].score == 6.0
        for dim in all_dims
        if dim != "成长潜力"
    )


# ── 证据闸门 ─────────────────────────────────────────────────────────────────


def test_evidence_gate_nulls_unknown_refs():
    scores = {
        "专业技术能力": SubDimensionScores(score=6.0, evidence_refs=["p404"]),
    }
    report = apply_evidence_gate(scores, [_item("p1")])

    assert report.violations[0].kind == "unknown_refs"
    block = scores["专业技术能力"]
    assert block is not None
    assert block.score is None
    assert block.status == "failed"
    assert "证据闸门" in (block.reason or "")


def test_evidence_gate_keeps_label_mismatch_soft():
    scores = {"专业技术能力": SubDimensionScores(score=6.0, evidence_refs=["p1"])}
    report = apply_evidence_gate(scores, [_item("p1", supports=["成长潜力"])])

    assert report.ok
    assert report.label_mismatch == {"专业技术能力": ["p1"]}
    block = scores["专业技术能力"]
    assert block is not None and block.score == 6.0 and block.status == "ok"


def test_evidence_gate_missing_refs():
    scores = {"专业技术能力": SubDimensionScores(score=6.0)}
    report = apply_evidence_gate(scores, [_item("p1")])

    assert not report.ok
    assert scores["专业技术能力"].score is None


def test_validate_refs_sees_gate_input_shape():
    scores = {dim: None for dim in DIMENSION_ORDER}
    scores["专业技术能力"] = SubDimensionScores(score=6.0, evidence_refs=["p1"])
    assert validate_refs(scores, [_item("p1")]).ok


# ── 消息构造 ─────────────────────────────────────────────────────────────────


def test_build_messages_includes_anchor_summary_and_evidence():
    messages = build_dimension_messages(
        "专业技术能力",
        evidence_pool=[_item(text="订单模块上线")],
        profile_text="某大学本科，Java 实习",
    )
    system, user = messages[0]["content"], messages[1]["content"]
    assert "专业技术能力" in system
    assert "分数锚点" in system
    assert "有分数" not in system or "evidence_refs" in system
    assert "某大学本科" in user
    assert "[p1]" in user and "订单模块上线" in user
