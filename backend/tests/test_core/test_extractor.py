"""抽取服务测试（C 方案 M2，2026-11-17）：不联网、不连库。

覆盖：
- 一次调用产出五层 + 证据池，且**绝不产出分数**（模型越界也丢弃）；
- 失败三分类（provider / json / schema），错误信息不含简历正文（PII）；
- 证据池归一与 `source_layer` 挂接在抽取出口就已生效。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from app.core.dimensions.rubrics import DIMENSION_ORDER
from app.core.llm.prompts.resume_extraction import build_extraction_messages
from app.core.resume_agent.tools.extractor import ExtractionError, _extract_profile

_FULL_LAYERS = {
    "basic_info": {"name": "张三", "school": "某大学", "degree": "本科"},
    "intention": {"target_position": ["后端开发"], "target_city": ["北京"]},
    "practice": {
        "work_experiences": [
            {
                "company": "某公司",
                "position": "实习",
                "period": "2024.06-2024.11",
                "description": "独立开发订单模块",
            }
        ]
    },
    "hard_skills": {"tags": ["Java"], "certificates": ["CET-6"]},
    "evidence_pool": [
        {
            "id": "p1",
            "type": "work",
            "title": "后端实习",
            "text": "独立开发订单模块并上线",
            "skills": ["Java"],
            "supports_dimensions": ["实践经验背景", "专业技术能力"],
            "source_layer": "practice.work_experiences[0]",
        },
        {
            "id": "p2",
            "type": "cert",
            "title": "六级",
            "text": "CET-6",
            "supports_dimensions": ["基础资质条件"],
            "source_layer": "hard_skills.certificates[0]",
        },
    ],
}


def _fake_gateway(payload: dict, model: str = "deepseek") -> SimpleNamespace:
    response = SimpleNamespace(
        content=json.dumps(payload, ensure_ascii=False),
        response_metadata={"model": model},
    )
    return SimpleNamespace(ainvoke=AsyncMock(return_value=response))


async def _extract_with(payload: dict):
    with patch(
        "app.core.resume_agent.tools.extractor.get_llm_gateway",
        return_value=_fake_gateway(payload),
    ):
        return await _extract_profile("简历正文")


@pytest.mark.asyncio
async def test_extraction_returns_layers_and_evidence_without_scores():
    result = await _extract_with(_FULL_LAYERS)

    assert result.profile.basic_info.name == "张三"
    assert result.profile.dimension_scoring is None
    assert result.model == "deepseek"
    assert result.dropped_dimension_scoring is False
    assert "intention" in result.five_layers and "hard_skills" in result.five_layers
    assert [item.id for item in result.evidence_pool] == ["p1", "p2"]
    assert result.evidence_pool[0].supports_dimensions == ["实践经验背景", "专业技术能力"]
    # 归一后的池回填到 profile，后续只认这一个证据来源
    assert [item.id for item in result.profile.evidence_pool] == ["p1", "p2"]


@pytest.mark.asyncio
async def test_extraction_drops_scores_emitted_by_model():
    payload = dict(_FULL_LAYERS)
    payload["dimension_scoring"] = {
        "profile_type": "candidate",
        "dimensions": {
            dim: {"score": 9.9, "sub_dimensions": {}} for dim in DIMENSION_ORDER
        },
    }
    result = await _extract_with(payload)

    assert result.dropped_dimension_scoring is True
    assert result.profile.dimension_scoring is None
    assert "dimension_scoring" not in result.five_layers


@pytest.mark.asyncio
async def test_json_invalid_is_classified_and_pii_safe():
    response = SimpleNamespace(content="这不是 JSON：姓名张三 电话13800001111", response_metadata={})
    with patch(
        "app.core.resume_agent.tools.extractor.get_llm_gateway",
        return_value=SimpleNamespace(ainvoke=AsyncMock(return_value=response)),
    ):
        with pytest.raises(ExtractionError) as excinfo:
            await _extract_profile("简历正文")

    assert excinfo.value.kind == "json_invalid"
    message = str(excinfo.value)
    assert "张三" not in message and "13800001111" not in message
    assert "fp=" in message  # 只有指纹可对齐


@pytest.mark.asyncio
async def test_schema_invalid_is_classified_and_pii_safe():
    payload = dict(_FULL_LAYERS)
    payload["evidence_pool"] = "不是数组"
    with pytest.raises(ExtractionError) as excinfo:
        await _extract_with(payload)

    assert excinfo.value.kind == "schema_invalid"
    message = str(excinfo.value)
    assert "不是数组" not in message  # 错误信息只带字段路径/类型，不带输入值
    assert "evidence_pool" in message


@pytest.mark.asyncio
async def test_provider_error_is_classified():
    failing = SimpleNamespace(
        ainvoke=AsyncMock(side_effect=RuntimeError("gateway down"))
    )
    with patch(
        "app.core.resume_agent.tools.extractor.get_llm_gateway",
        return_value=failing,
    ):
        with pytest.raises(ExtractionError) as excinfo:
            await _extract_profile("简历正文")

    assert excinfo.value.kind == "provider_error"


@pytest.mark.asyncio
async def test_evidence_normalized_at_extraction_boundary():
    payload = {
        "basic_info": {"name": "李四"},
        "practice": {
            "work_experiences": [
                {"company": "A", "period": None, "description": "做了事"}
            ]
        },
        "evidence_pool": [
            {
                "id": "",
                "type": "weird",
                "text": "独立完成",
                "supports_dimensions": ["专业技术能力", "乱写的维度"],
                "source_layer": "practice.not_exist[0]",
            },
            {"id": "p9", "text": "   "},  # 空文本 → 丢弃
            {"id": "p9", "text": "重复 id"},  # 与上一条同 id：先出现者被丢空文本后，这条可保留
        ],
    }
    result = await _extract_with(payload)

    assert [item.id for item in result.evidence_pool] == ["p1", "p9"]
    first = result.evidence_pool[0]
    assert first.type == "other"
    assert first.supports_dimensions == ["专业技术能力"]
    assert first.source_layer is None  # 指不到五层非空内容 → 清空
    assert result.evidence_pool[1].text == "重复 id"


def test_prompt_contains_six_dimensions_and_ban_on_scores():
    messages = build_extraction_messages("简历正文")
    assert len(messages) == 2 and messages[0]["role"] == "system"
    system = messages[0]["content"]
    for dim in DIMENSION_ORDER:
        assert dim in system
    assert "不要输出任何分数" in system
    assert "评分由后续独立步骤完成" in system
    assert "1–10" not in system  # 抽取层不挂量表
    assert "简历正文" in messages[1]["content"]
