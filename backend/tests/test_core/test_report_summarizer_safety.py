"""P1-6：报告摘要正文必须过内容合规。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from app.core.job_agent.tools.report_summarizer import report_summarizer


@pytest.mark.asyncio
async def test_unsafe_report_is_rejected():
    gateway = SimpleNamespace(ainvoke=AsyncMock(return_value=SimpleNamespace(content="保证录取，百分百通过")))
    with patch(
        "app.core.job_agent.tools.report_summarizer.get_llm_gateway", return_value=gateway
    ):
        result = await report_summarizer.ainvoke({"data": "行业数据", "industry": "互联网"})

    assert result["source"] == "rejected"
    assert result["is_ai_enriched"] is False
    assert "保证录取" not in result["summary"]


@pytest.mark.asyncio
async def test_safe_report_keeps_disclaimer():
    gateway = SimpleNamespace(ainvoke=AsyncMock(return_value=SimpleNamespace(content="### 行业概览\n正常趋势")))
    with patch(
        "app.core.job_agent.tools.report_summarizer.get_llm_gateway", return_value=gateway
    ):
        result = await report_summarizer.ainvoke({"data": "行业数据", "industry": "互联网"})

    assert result["source"] == "llm"
    assert "以上内容仅供参考" in result["summary"]
