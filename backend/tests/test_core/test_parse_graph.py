"""解析入口测试（S10，2026-11-18）：模式解析 + 两条链路 dry-run。

- `single`：现状单次调用（回滚通道）；
- `split`（默认）：抽取 + 逐维打分 → 返回证据池/scoring_meta/warnings。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from app.config import get_settings
from app.core.dimensions.rubrics import DIMENSION_ORDER
from app.core.resume_agent.parse_graph import parse_resume_only, resolve_scoring_mode
from app.core.resume_agent.schemas import ParsedResume


def _scoring(score: float = 5.0) -> dict:
    return {
        "profile_type": "candidate",
        "dimensions": {
            dim: {"score": score, "sub_dimensions": {}} for dim in DIMENSION_ORDER
        },
    }


def test_resolve_mode_defaults_to_split(monkeypatch):
    monkeypatch.setattr(get_settings(), "resume_scoring_mode", "split")
    assert resolve_scoring_mode() == "split"


def test_resolve_mode_rejects_unknown():
    with pytest.raises(ValueError, match="未知的简历打分模式"):
        resolve_scoring_mode("weird")


@pytest.mark.asyncio
async def test_single_mode_dry_run(monkeypatch):
    monkeypatch.setattr(get_settings(), "resume_scoring_mode", "single")
    fake_parsed = {
        "basic_info": {"name": "张三"},
        "dimension_scoring": _scoring(4.2),
    }
    with patch(
        "app.core.resume_agent.tools.resume_parser._parse_resume",
        new_callable=AsyncMock,
        return_value=fake_parsed,
    ), patch(
        "app.core.resume_agent.tools.pdf_text_extractor._extract_pdf_text",
        return_value={"raw_text": "x", "page_count": 1, "truncated": False},
    ):
        out = await parse_resume_only("resume.pdf", resume_id=1)

    assert out["scoring_mode"] == "single"
    assert out["dimension_scoring"] == fake_parsed["dimension_scoring"]
    assert out["evidence_pool"] == []
    assert out["scoring_meta"] == {"mode": "single"}


@pytest.mark.asyncio
async def test_single_mode_reuses_given_raw_text():
    """审计 D：传入 `raw_text` 时跳过抽取节点（不再同步跑 pdfplumber）。"""
    fake_parsed = {"basic_info": {"name": "李四"}, "dimension_scoring": _scoring()}
    with patch(
        "app.core.resume_agent.tools.resume_parser._parse_resume",
        new_callable=AsyncMock,
        return_value=fake_parsed,
    ), patch(
        "app.core.resume_agent.tools.pdf_text_extractor._extract_pdf_text",
        side_effect=AssertionError("不该重复抽取"),
    ) as extractor:
        out = await parse_resume_only(
            "resume.pdf",
            resume_id=2,
            raw_text="已经抽好的正文",
            page_count=3,
            scoring_mode="single",
        )

    extractor.assert_not_called()
    assert out["raw_text"] == "已经抽好的正文"
    assert out["page_count"] == 3
    assert out["parsed_resume"] == fake_parsed


@pytest.mark.asyncio
async def test_split_mode_returns_evidence_meta_and_warnings():
    fake_scoring = _scoring(6.0)

    async def _fake_extract_profile(state):
        return {
            "parsed_resume": {"basic_info": {"name": "王五"}},
            "evidence_pool": [{"id": "p1", "type": "work", "text": "做了订单模块"}],
            "basic_info": {"name": "王五"},
            "status": "extracted",
        }

    async def _fake_score_dimensions(state):
        return {
            "dimension_scoring": fake_scoring,
            "scoring_meta": {"mode": "split", "dims_ok": 6, "evidence_count": 1},
            "warnings": ["1 个维度没有证据：成长潜力（可去补充面板填充）"],
            "status": "scored",
        }

    with patch(
        "app.core.resume_agent.parse_graph.node_extract_profile", new=_fake_extract_profile
    ), patch(
        "app.core.resume_agent.parse_graph.node_score_dimensions", new=_fake_score_dimensions
    ):
        out = await parse_resume_only(
            "resume.pdf", resume_id=3, raw_text="正文", scoring_mode="split"
        )

    assert out["scoring_mode"] == "split"
    assert out["dimension_scoring"] == fake_scoring
    assert out["evidence_pool"] == [{"id": "p1", "type": "work", "text": "做了订单模块"}]
    assert out["scoring_meta"]["dims_ok"] == 6
    assert out["warnings"]
    # 落库用的 parsed_resume 必须带上评分与证据（前端复用/补充都依赖它）
    assert out["parsed_resume"]["dimension_scoring"] == fake_scoring
    assert out["parsed_resume"]["evidence_pool"] == out["evidence_pool"]
    ParsedResume.model_validate(out["parsed_resume"])


@pytest.mark.asyncio
async def test_default_mode_uses_settings(monkeypatch):
    monkeypatch.setattr(get_settings(), "resume_scoring_mode", "single")
    fake_parsed = {"basic_info": {"name": "赵六"}, "dimension_scoring": _scoring()}
    with patch(
        "app.core.resume_agent.tools.resume_parser._parse_resume",
        new_callable=AsyncMock,
        return_value=fake_parsed,
    ), patch(
        "app.core.resume_agent.tools.pdf_text_extractor._extract_pdf_text",
        return_value={"raw_text": "x", "page_count": 1, "truncated": False},
    ):
        out = await parse_resume_only("resume.pdf", resume_id=4)

    assert out["scoring_mode"] == "single"
