"""P0-3：知识检索空结果必须带原因。"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from app.core.agent.tools.knowledge import career_knowledge_search


@pytest.mark.asyncio
async def test_returns_hits_unchanged():
    hits = [{"id": 1, "title": "t", "content": "c", "category": None, "distance": 0.1}]
    with patch(
        "app.core.agent.tools.knowledge.search_knowledge",
        AsyncMock(return_value=hits),
    ):
        result = await career_knowledge_search.ainvoke({"query": "q", "top_k": 3})

    assert result["hits"] == hits
    assert "reason" not in result


@pytest.mark.asyncio
async def test_empty_base_returns_reason():
    async def _empty(_query, top_k=5, category=None, diagnostics=None):
        if diagnostics is not None:
            diagnostics["degraded"] = False
        return []

    with patch(
        "app.core.agent.tools.knowledge.search_knowledge", AsyncMock(side_effect=_empty)
    ), patch(
        "app.core.agent.tools.knowledge.knowledge_count", AsyncMock(return_value=0)
    ):
        result = await career_knowledge_search.ainvoke({"query": "q"})

    assert result["hits"] == []
    assert result["reason"] == "knowledge_base_empty"


@pytest.mark.asyncio
async def test_no_match_returns_reason():
    async def _empty(_query, top_k=5, category=None, diagnostics=None):
        if diagnostics is not None:
            diagnostics["degraded"] = False
        return []

    with patch(
        "app.core.agent.tools.knowledge.search_knowledge", AsyncMock(side_effect=_empty)
    ), patch(
        "app.core.agent.tools.knowledge.knowledge_count", AsyncMock(return_value=46)
    ):
        result = await career_knowledge_search.ainvoke({"query": "q"})

    assert result["hits"] == []
    assert result["reason"] == "no_match"


@pytest.mark.asyncio
async def test_degraded_with_hits_is_visible_to_model():
    """降级且有结果时，模型也必须看到 degraded 标记，不能以为结果是完整的。"""
    hits = [{"id": 1, "title": "t", "content": "c"}]

    async def _degraded_hits(_query, top_k=5, category=None, diagnostics=None):
        if diagnostics is not None:
            diagnostics["degraded"] = True
            diagnostics["degraded_reason"] = "timeout"
            diagnostics["mode"] = "hybrid"
            diagnostics["fusion"] = "rrf"
        return hits

    with patch(
        "app.core.agent.tools.knowledge.search_knowledge",
        AsyncMock(side_effect=_degraded_hits),
    ):
        result = await career_knowledge_search.ainvoke({"query": "q"})

    assert result["hits"] == hits
    assert result["degraded"] is True
    assert result["degraded_reason"] == "timeout"
    assert "降级" in result["hint"]


@pytest.mark.asyncio
async def test_degraded_returns_reason():
    async def _degraded(_query, top_k=5, category=None, diagnostics=None):
        if diagnostics is not None:
            diagnostics["degraded"] = True
        return []

    with patch(
        "app.core.agent.tools.knowledge.search_knowledge", AsyncMock(side_effect=_degraded)
    ), patch(
        "app.core.agent.tools.knowledge.knowledge_count", AsyncMock(return_value=46)
    ):
        result = await career_knowledge_search.ainvoke({"query": "q"})

    assert result["hits"] == []
    assert result["reason"] == "degraded"


@pytest.mark.asyncio
async def test_tool_clamps_top_k_to_20():
    mock = AsyncMock(return_value=[])
    with patch("app.core.agent.tools.knowledge.search_knowledge", mock), patch(
        "app.core.agent.tools.knowledge.knowledge_count", AsyncMock(return_value=1)
    ):
        await career_knowledge_search.ainvoke({"query": "q", "top_k": 10000})

    assert mock.await_args.kwargs["top_k"] == 20
