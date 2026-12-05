from __future__ import annotations

from langchain_core.tools import tool
from loguru import logger

from app.core.rag.retriever import knowledge_count, search_knowledge


@tool
async def career_knowledge_search(
    query: str,
    top_k: int = 5,
    category: str | None = None,
) -> dict:
    """Search the career knowledge base for relevant information.

    Uses vector similarity search to find career-related knowledge entries
    (industry trends, job requirements, skill development paths, etc.).

    Args:
        query: Natural-language search query (e.g., "前端开发需要什么技能").
        top_k: Maximum number of results to return (default 5, max 20).
        category: Optional category filter (e.g., "career", "job", "skill").

    Returns:
        Dict with hits (list of {id, title, content, category, distance, metadata}).
    """
    top_k = min(max(top_k, 1), 20)

    diagnostics: dict = {}
    hits = await search_knowledge(
        query, top_k=top_k, category=category, diagnostics=diagnostics
    )

    result = {
        "hits": hits,
        "degraded": bool(diagnostics.get("degraded")),
        "mode": diagnostics.get("mode"),
        "fusion": diagnostics.get("fusion"),
    }
    if diagnostics.get("degraded"):
        result["degraded_reason"] = diagnostics.get("degraded_reason")
        result["hint"] = "向量检索不可用（{}），本次已降级为关键词检索；结果可能不完整，请勿据此编造。".format(
            diagnostics.get("degraded_reason") or "unknown"
        )

    if hits:
        logger.info(
            "Knowledge search tool | query={!r:.60} | hits={} | degraded={}",
            query,
            len(hits),
            result["degraded"],
        )
        return result

    # P0-3：空结果必须带原因，模型才能区分"库空 / 没命中 / 服务降级"
    if diagnostics.get("degraded"):
        reason = "degraded"
        hint = result["hint"]
    else:
        try:
            total = await knowledge_count()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Knowledge count failed | error={}", exc)
            total = -1
        if total == 0:
            reason = "knowledge_base_empty"
            hint = "知识库暂无相关条目，请勿编造。"
        else:
            reason = "no_match"
            hint = "知识库有数据但未命中相关条目；请基于已知信息回答，勿编造。"

    logger.info(
        "Knowledge search tool empty | query={!r:.60} | reason={} | degraded={}",
        query,
        reason,
        diagnostics.get("degraded", False),
    )
    result["reason"] = reason
    result["hint"] = hint
    return result
