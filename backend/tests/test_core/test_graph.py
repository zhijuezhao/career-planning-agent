"""解析链路节点/图测试（S10，2026-11-18）。

split（默认）：`extract_pdf → extract_profile → score_dimensions → map_layers`；
single（回滚）：`extract_pdf → parse_resume → map_layers`。
本文件钉住两条图的结构、3 个通用节点、以及 split 两个新节点的产出形状。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from app.core.dimensions.rubrics import DIMENSION_ORDER
from app.core.resume_agent.parse_graph import build_parse_graph
from app.core.resume_agent.parse_nodes import (
    node_extract_pdf,
    node_extract_profile,
    node_map_layers,
    node_parse_resume,
    node_score_dimensions,
)
from app.core.resume_agent.schemas import EvidenceItem, ParsedResume, SubDimensionScores
from app.core.resume_agent.tools.extractor import ExtractionResult


def test_split_graph_has_four_nodes():
    graph = build_parse_graph("split")
    nodes = set(graph.nodes)
    assert {"extract_pdf", "extract_profile", "score_dimensions", "map_layers"} <= nodes
    for dead in ("write_scores", "embed_profile", "generate_report", "persist"):
        assert dead not in nodes


def test_single_graph_has_three_nodes():
    graph = build_parse_graph("single")
    nodes = set(graph.nodes)
    assert {"extract_pdf", "parse_resume", "map_layers"} <= nodes
    assert "score_dimensions" not in nodes
    assert "extract_profile" not in nodes


def test_unknown_mode_raises():
    with pytest.raises(ValueError, match="未知的简历打分模式"):
        build_parse_graph("weird")


def test_compiled_graph_is_runnable():
    assert hasattr(build_parse_graph("split"), "ainvoke")


@pytest.mark.asyncio
async def test_node_extract_pdf():
    mock_result = {"raw_text": "简历内容", "page_count": 2, "truncated": False}

    with patch(
        "app.core.resume_agent.tools.pdf_text_extractor._extract_pdf_text",
        return_value=mock_result,
    ):
        result = await node_extract_pdf({"resume_id": 1, "file_path": "/tmp/test.pdf"})

    assert result["raw_text"] == "简历内容"
    assert result["page_count"] == 2
    assert result["status"] == "parsing"


@pytest.mark.asyncio
async def test_node_extract_pdf_skips_when_text_ready():
    """审计 D：调用方已抽好文本（skip_extract）→ 不再同步跑 pdfplumber。"""
    with patch(
        "app.core.resume_agent.tools.pdf_text_extractor._extract_pdf_text",
        side_effect=AssertionError("不该再抽一次"),
    ) as extractor:
        result = await node_extract_pdf(
            {"resume_id": 1, "file_path": "/tmp/test.pdf", "skip_extract": True}
        )

    extractor.assert_not_called()
    assert result == {"status": "parsing"}


@pytest.mark.asyncio
async def test_node_parse_resume_single_mode():
    mock_parsed = {"basic_info": {"name": "张三"}, "dimension_scoring": None}
    with patch(
        "app.core.resume_agent.tools.resume_parser._parse_resume",
        new_callable=AsyncMock,
        return_value=mock_parsed,
    ):
        result = await node_parse_resume({"resume_id": 1, "raw_text": "简历文本"})

    assert result["parsed_resume"]["basic_info"]["name"] == "张三"
    assert result["status"] == "parsed"


@pytest.mark.asyncio
async def test_node_extract_profile_returns_evidence_pool():
    profile = {
        "basic_info": {"name": "李四"},
        "practice": {"work_experiences": [{"company": "A", "description": "做了订单模块"}]},
    }
    extraction = ExtractionResult(
        profile=ParsedResume.model_validate(profile),
        five_layers={"practice": {"work_experiences": [{"company": "A"}]}},
        evidence_pool=[
            EvidenceItem(
                id="p1",
                type="work",
                title="实习",
                text="做了订单模块",
                supports_dimensions=["实践经验背景"],
            )
        ],
        model="deepseek",
    )
    with patch(
        "app.core.resume_agent.tools.extractor._extract_profile",
        new=AsyncMock(return_value=extraction),
    ):
        result = await node_extract_profile({"resume_id": 1, "raw_text": "简历"})

    assert result["status"] == "extracted"
    assert [item["id"] for item in result["evidence_pool"]] == ["p1"]
    assert result["parsed_resume"]["basic_info"]["name"] == "李四"


@pytest.mark.asyncio
async def test_node_score_dimensions_assembles_six_keys_and_warnings():
    pool = [
        EvidenceItem(
            id="p1",
            type="work",
            text="证据",
            supports_dimensions=list(DIMENSION_ORDER),
        )
    ]
    good = {
        dim: SubDimensionScores(score=6.0, evidence_refs=["p1"], status="ok")
        for dim in DIMENSION_ORDER
    }
    missing = dict(good)
    missing["成长潜力"] = None  # 打分失败

    with patch(
        "app.core.resume_agent.dimension_scoring.score_dimensions",
        new=AsyncMock(return_value=missing),
    ):
        result = await node_score_dimensions(
            {
                "resume_id": 1,
                "parsed_resume": {"basic_info": {"name": "张三"}},
                "evidence_pool": [item.model_dump() for item in pool],
            }
        )

    dims = result["dimension_scoring"]["dimensions"]
    assert set(dims) == set(DIMENSION_ORDER)
    assert dims["成长潜力"] is None
    assert dims["专业技术能力"]["score"] == 6.0
    assert result["scoring_meta"]["dims_ok"] == 5
    assert result["scoring_meta"]["dims_failed"] == 1
    assert any("成长潜力" in warning for warning in result["warnings"])


@pytest.mark.asyncio
async def test_node_map_layers():
    parsed_resume = {
        "basic_info": {"name": "张三"},
        "intention": {"target_position": ["后端开发"], "target_city": ["上海"]},
        "traits": {},
        "practice": {},
        "soft_skills": {},
        "hard_skills": {"tags": ["Java"]},
        "dimension_scoring": None,
    }
    result = await node_map_layers({"resume_id": 1, "parsed_resume": parsed_resume})

    assert "five_layers" in result
    assert "intention" in result["five_layers"]
    assert "hard_skills" in result["five_layers"]
