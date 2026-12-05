from unittest.mock import AsyncMock, patch

import pytest
from app.config import get_settings
from app.core.rag import retriever
from app.core.rag.embeddings import aembed_query, aembed_texts
from app.core.rag.retriever import search_knowledge
from app.domain.models.vector import CareerKnowledge
from sqlalchemy import delete
from tests.conftest import test_session_factory

TEST_TITLE_PREFIX = "T14_TEST_KNOWLEDGE"


def make_vector(seed: float) -> list[float]:
    return [seed if i % 50 == 0 else 0.0 for i in range(1024)]


async def seed_knowledge_row(title: str, vector: list[float], category: str = "career") -> int:
    async with test_session_factory() as session:
        row = CareerKnowledge(
            title=title,
            content="测试知识内容，描述岗位发展路径与技能要求。",
            category=category,
            embedding=vector,
        )
        session.add(row)
        await session.flush()
        row_id = row.id
        await session.commit()
        return row_id


async def cleanup_knowledge_rows():
    async with test_session_factory() as session:
        await session.execute(
            delete(CareerKnowledge).where(CareerKnowledge.title.like(f"{TEST_TITLE_PREFIX}%"))
        )
        await session.commit()


@pytest.mark.asyncio
async def test_search_empty_query_returns_empty():
    mock_embed = AsyncMock(return_value=[])
    with patch("app.core.rag.retriever.aembed_query", mock_embed):
        hits = await search_knowledge("   ")

    assert hits == []
    mock_embed.assert_not_called()


@pytest.mark.asyncio
async def test_search_finds_exact_match_with_injected_session():
    target_title = f"{TEST_TITLE_PREFIX}_EXACT"
    await cleanup_knowledge_rows()
    try:
        target_vector = make_vector(0.5)
        target_id = await seed_knowledge_row(target_title, target_vector, category="career")

        mock_embed = AsyncMock(return_value=make_vector(0.5))
        with patch("app.core.rag.retriever.aembed_query", mock_embed):
            async with test_session_factory() as session:
                hits = await search_knowledge("前端开发岗位的知识", top_k=5, session=session)

        assert len(hits) >= 1
        top_hit = hits[0]
        assert top_hit["id"] == target_id
        assert top_hit["title"] == target_title
        assert top_hit["category"] == "career"
        assert top_hit["distance"] <= 0.001
        assert "content" in top_hit
    finally:
        await cleanup_knowledge_rows()


@pytest.mark.asyncio
async def test_search_category_filter_excludes_other_categories():
    await cleanup_knowledge_rows()
    try:
        target_vector = make_vector(0.5)
        await seed_knowledge_row(f"{TEST_TITLE_PREFIX}_JOB", target_vector, category="job")
        await seed_knowledge_row(f"{TEST_TITLE_PREFIX}_CAREER", target_vector, category="career")

        mock_embed = AsyncMock(return_value=make_vector(0.5))
        with patch("app.core.rag.retriever.aembed_query", mock_embed):
            async with test_session_factory() as session:
                hits = await search_knowledge("职业发展", category="job", session=session)

        assert len(hits) >= 1
        assert all(h["category"] == "job" for h in hits)
        assert all(h["title"].endswith("_JOB") for h in hits)
    finally:
        await cleanup_knowledge_rows()


@pytest.mark.asyncio
async def test_aembed_query_delegates_to_embeddings():
    fake_vector = [0.1] * 1024
    mock_embeddings = AsyncMock()
    mock_embeddings.aembed_query = AsyncMock(return_value=fake_vector)

    with patch("app.core.rag.embeddings.get_embeddings", return_value=mock_embeddings):
        result = await aembed_query("职业规划咨询")

    assert result == fake_vector
    mock_embeddings.aembed_query.assert_called_once_with("职业规划咨询")


@pytest.mark.asyncio
async def test_aembed_texts_batch():
    fake_vectors = [[0.1] * 1024, [0.2] * 1024]
    mock_embeddings = AsyncMock()
    mock_embeddings.aembed_documents = AsyncMock(return_value=fake_vectors)

    with patch("app.core.rag.embeddings.get_embeddings", return_value=mock_embeddings):
        result = await aembed_texts(["文本一", "文本二"])

    assert result == fake_vectors
    mock_embeddings.aembed_documents.assert_called_once_with(["文本一", "文本二"])


@pytest.mark.asyncio
async def test_aembed_texts_empty():
    result = await aembed_texts([])
    assert result == []


@pytest.mark.asyncio
async def test_search_max_distance_filters_far_rows():
    await cleanup_knowledge_rows()
    try:
        near_title = f"{TEST_TITLE_PREFIX}_NEAR"
        far_title = f"{TEST_TITLE_PREFIX}_FAR"
        await seed_knowledge_row(near_title, make_vector(0.5), category="career")
        await seed_knowledge_row(far_title, make_vector(-0.5), category="career")

        mock_embed = AsyncMock(return_value=make_vector(0.5))
        with patch("app.core.rag.retriever.aembed_query", mock_embed):
            async with test_session_factory() as session:
                hits = await search_knowledge(
                    "测试检索", max_distance=0.5, session=session
                )

        titles = [h["title"] for h in hits]
        assert near_title in titles
        assert far_title not in titles
    finally:
        await cleanup_knowledge_rows()


@pytest.mark.asyncio
async def test_embedding_failure_degrades_to_keyword():
    """P0-2：embedding 抛错时不能 500，应降级关键词并标记 diagnostics。"""
    diagnostics: dict = {}
    fake_keyword_hits = [{"id": 1, "title": "t", "content": "c", "source": "keyword"}]
    with patch(
        "app.core.rag.retriever.aembed_query",
        AsyncMock(side_effect=RuntimeError("embedding quota exhausted")),
    ), patch(
        "app.core.rag.retriever._keyword_search_in_session",
        AsyncMock(return_value=fake_keyword_hits),
    ):
        async with test_session_factory() as session:
            hits = await search_knowledge(
                "前端开发", session=session, diagnostics=diagnostics
            )

    assert hits == fake_keyword_hits
    assert diagnostics["degraded"] is True
    assert diagnostics["fallback"] is True


@pytest.mark.asyncio
async def test_search_knowledge_clamps_top_k():
    """P2-9：直接调用 top_k=10000 也必须夹到 50。"""
    captured: dict = {}

    async def _fake_vector(session, query, vector, top_k, category, max_distance):
        captured["top_k"] = top_k
        return []

    with patch(
        "app.core.rag.retriever.aembed_query", AsyncMock(return_value=[0.1] * 1024)
    ), patch("app.core.rag.retriever._retriever_mode", return_value="vector"), patch(
        "app.core.rag.retriever._vector_search", side_effect=_fake_vector
    ):
        async with test_session_factory() as session:
            await search_knowledge("前端", top_k=10000, session=session)

    assert captured["top_k"] == 50


@pytest.mark.asyncio
async def test_embedding_timeout_degrades_and_returns_fast(monkeypatch):
    """降级必须有超时：embedding 慢时不能把关键词路径一起拖死。"""
    import asyncio

    async def _slow_embed(_query):
        await asyncio.sleep(1.0)
        return [0.1] * 1024

    settings = get_settings()
    monkeypatch.setattr(settings, "rag_embedding_timeout_seconds", 0.05)
    monkeypatch.setattr(settings, "rag_embedding_failure_threshold", 99)
    monkeypatch.setattr(retriever, "_embedding_failures", 0)
    monkeypatch.setattr(retriever, "_embedding_open_until", 0.0)
    diagnostics: dict = {}

    with patch("app.core.rag.retriever.aembed_query", side_effect=_slow_embed), patch(
        "app.core.rag.retriever._keyword_search_in_session", AsyncMock(return_value=[])
    ):
        async with test_session_factory() as session:
            hits = await search_knowledge("前端", session=session, diagnostics=diagnostics)

    assert hits == []
    assert diagnostics["degraded"] is True
    assert diagnostics["degraded_reason"] == "timeout"


@pytest.mark.asyncio
async def test_embedding_circuit_breaker_skips_provider(monkeypatch):
    """连续失败达到阈值后，冷却期内不再调用 embedding。"""
    settings = get_settings()
    monkeypatch.setattr(settings, "rag_embedding_failure_threshold", 1)
    monkeypatch.setattr(settings, "rag_embedding_cooldown_seconds", 60.0)
    monkeypatch.setattr(retriever, "_embedding_failures", 0)
    monkeypatch.setattr(retriever, "_embedding_open_until", 0.0)
    embed = AsyncMock(side_effect=RuntimeError("provider down"))

    with patch("app.core.rag.retriever.aembed_query", embed), patch(
        "app.core.rag.retriever._keyword_search_in_session", AsyncMock(return_value=[])
    ):
        async with test_session_factory() as session:
            await search_knowledge("第一次", session=session)
            diagnostics: dict = {}
            await search_knowledge("第二次", session=session, diagnostics=diagnostics)

    assert embed.await_count == 1
    assert diagnostics["degraded_reason"] == "circuit_open"
