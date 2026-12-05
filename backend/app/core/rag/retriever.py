from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.rag.embeddings import aembed_query
from app.core.rag.text import to_tsquery_string
from app.domain.models.vector import CareerKnowledge

#: 关键词路召回倍数：先多取一点再和向量路合并，避免"关键词命中的那几条"因为
#: 向量路只取 top_k 而被整体挤掉。
KEYWORD_OVERFETCH = 2

#: embedding 熔断状态（进程内；多 worker 各一份，已能把"每次都等超时"变成"冷却期内立刻降级"）。
_embedding_failures = 0
_embedding_open_until = 0.0


def _retriever_mode() -> str:
    """当前检索模式（``vector`` | ``hybrid``）。脏配置一律退回 ``vector``（零行为变化）。"""
    raw = (get_settings().retriever_mode or "").strip().lower()
    return "hybrid" if raw == "hybrid" else "vector"


def _retriever_fusion() -> str:
    raw = (get_settings().retriever_fusion or "").strip().lower()
    return "rrf" if raw == "rrf" else "weighted"


def _embedding_circuit_open() -> bool:
    return time.monotonic() < _embedding_open_until


def _record_embedding_success() -> None:
    global _embedding_failures, _embedding_open_until
    _embedding_failures = 0
    _embedding_open_until = 0.0


def _record_embedding_failure(reason: str) -> None:
    global _embedding_failures, _embedding_open_until
    settings = get_settings()
    _embedding_failures += 1
    if _embedding_failures >= max(1, settings.rag_embedding_failure_threshold):
        _embedding_open_until = time.monotonic() + settings.rag_embedding_cooldown_seconds
        logger.warning(
            "Knowledge embedding circuit opened | reason={} | failures={} | cooldown={}s",
            reason,
            _embedding_failures,
            settings.rag_embedding_cooldown_seconds,
        )


def _hit(knowledge: CareerKnowledge, *, distance: float | None, source: str) -> dict[str, Any]:
    return {
        "id": knowledge.id,
        "title": knowledge.title,
        "content": knowledge.content,
        "category": knowledge.category,
        "distance": distance,
        # 明确区分两路语义：向量相似度与关键词 ts_rank 不再共用一个 similarity
        "vector_similarity": None if distance is None else 1.0 - float(distance),
        "keyword_score": None,
        "vector_rank": None,
        "keyword_rank": None,
        "score": None,
        "metadata": knowledge.metadata_,
        "source": source,
    }


async def _with_session(
    session: AsyncSession | None,
    runner: Callable[[AsyncSession], Awaitable[list[dict]]],
) -> list[dict]:
    """调用方给了 session 就用它，否则自己开一个（与既有约定一致）。"""
    if session is not None:
        return await runner(session)

    from app.infrastructure.database import async_session_factory

    async with async_session_factory() as owned_session:
        return await runner(owned_session)


async def search_knowledge(
    query: str,
    top_k: int = 5,
    category: str | None = None,
    max_distance: float | None = None,
    session: AsyncSession | None = None,
    diagnostics: dict[str, Any] | None = None,
) -> list[dict]:
    """Search career_knowledge table（默认混合检索；``RETRIEVER_MODE=vector`` 可回滚）。

    Args:
        query: Natural-language query text.
        top_k: Max number of results to return（内部夹到 1..50）。
        category: Optional category filter.
        max_distance: Optional cosine-distance cutoff (lower = more similar)。
            **只作用于向量路** —— 关键词命中没有"距离"这个概念。
        session: Optional injected session (for tests / callers owning a transaction).
        diagnostics: Optional dict filled with ``{mode, degraded, fallback}``，
            供工具层判断"空结果"到底是库空、没命中还是向量服务故障。

    Returns:
        List of hits: ``{id, title, content, category, distance, similarity, metadata, source}``。
        ``source`` ∈ ``vector`` | ``keyword`` | ``hybrid``。
    """
    # P2-9：函数自身夹紧 top_k，防止绕过工具层直接调用时 top_k=10000 打库
    top_k = min(max(int(top_k), 1), 50)
    settings = get_settings()
    mode = _retriever_mode()
    fusion = _retriever_fusion()
    if diagnostics is not None:
        diagnostics.clear()
        diagnostics.update(
            {
                "mode": mode,
                "fusion": fusion,
                "degraded": False,
                "degraded_reason": None,
                "fallback": False,
            }
        )
    if not query.strip():
        return []

    # P0-2：embedding 是外部单点，失败时不能让整条 RAG 500；降级到关键词路
    # 用户补充：降级必须有超时 + 熔断，否则 embedding 慢时"降级路径"反而最慢。
    vector: list[float] | None = None
    degraded_reason: str | None = None
    if _embedding_circuit_open():
        degraded_reason = "circuit_open"
        logger.warning("Knowledge embedding skipped, circuit open | query={!r:.60}", query)
    else:
        try:
            vector = await asyncio.wait_for(
                aembed_query(query), timeout=max(0.1, settings.rag_embedding_timeout_seconds)
            )
            _record_embedding_success()
        except asyncio.TimeoutError:
            degraded_reason = "timeout"
            _record_embedding_failure("timeout")
            logger.warning(
                "Knowledge embedding timeout, degrade to keyword | query={!r:.60} | timeout={}s",
                query,
                settings.rag_embedding_timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - 外部 provider 的任何异常都应降级
            degraded_reason = "error"
            _record_embedding_failure("error")
            logger.warning(
                "Knowledge embedding failed, degrade to keyword | query={!r:.60} | error={}",
                query,
                exc,
            )

    if degraded_reason is not None:
        if diagnostics is not None:
            diagnostics["degraded"] = True
            diagnostics["degraded_reason"] = degraded_reason

    if mode != "hybrid" or vector is None:
        if vector is None:
            if diagnostics is not None:
                diagnostics["fallback"] = True
            return await _with_session(
                session,
                lambda s: _keyword_search_in_session(s, query, top_k, category),
            )
        return await _with_session(
            session,
            lambda s: _vector_search(s, query, vector, top_k, category, max_distance),
        )

    async def _run(s: AsyncSession) -> list[dict]:
        vector_hits = await _vector_search(
            s, query, vector, top_k * KEYWORD_OVERFETCH, category, max_distance
        )
        # P1-1：绝对门槛，避免 min-max 把 0.90/0.95 的微小差异放大成 0/1
        if settings.hybrid_min_similarity > 0:
            vector_hits = [
                hit
                for hit in vector_hits
                if (hit.get("vector_similarity") or 0.0) >= settings.hybrid_min_similarity
            ]
        keyword_hits = await _keyword_search_in_session(
            s, query, top_k * KEYWORD_OVERFETCH, category
        )
        if fusion == "rrf":
            merged = merge_hits_rrf(
                vector_hits,
                keyword_hits,
                vector_weight=settings.hybrid_vector_weight,
                keyword_weight=settings.hybrid_keyword_weight,
                top_k=top_k,
                rrf_k=settings.rrf_k,
            )
        else:
            merged = merge_hits(
                vector_hits,
                keyword_hits,
                vector_weight=settings.hybrid_vector_weight,
                keyword_weight=settings.hybrid_keyword_weight,
                top_k=top_k,
            )
        logger.info(
            "Knowledge hybrid search | query={!r:.60} | fusion={} | vector={} | keyword={} | merged={} | degraded={}",
            query,
            fusion,
            len(vector_hits),
            len(keyword_hits),
            len(merged),
            degraded_reason,
        )
        return merged

    return await _with_session(session, _run)


async def knowledge_count(session: AsyncSession | None = None) -> int:
    """知识库总行数（工具层判定 ``knowledge_base_empty`` 用）。"""
    async def _count(s: AsyncSession) -> int:
        return int((await s.execute(select(func.count()).select_from(CareerKnowledge))).scalar() or 0)

    return await _with_session(session, _count)


async def keyword_search(
    query: str,
    top_k: int = 5,
    category: str | None = None,
    session: AsyncSession | None = None,
) -> list[dict]:
    """中文关键词检索（`jieba` 分词 + `tsquery`），命中项 ``source="keyword"``。

    `search_text` 未回填时 tsv 为空 → 返回空列表（调用方据此退化），**不报错**。
    """
    if not query.strip():
        return []
    return await _with_session(
        session, lambda s: _keyword_search_in_session(s, query, top_k, category)
    )


def merge_hits(
    vector_hits: list[dict],
    keyword_hits: list[dict],
    *,
    vector_weight: float,
    keyword_weight: float,
    top_k: int,
) -> list[dict]:
    """旧融合算法（min-max 加权）；``RETRIEVER_FUSION=weighted`` 时回滚使用。

    两路各自 min-max 后加权。已知缺陷是放大量纲差异（P1-1），新代码默认走
    :func:`merge_hits_rrf`。输出字段仍统一为
    ``distance/vector_similarity/keyword_score/vector_rank/keyword_rank/score``。
    """
    vector_scores: dict[int, float] = {
        int(hit["id"]): float(
            hit.get("vector_similarity")
            if hit.get("vector_similarity") is not None
            else 1.0 - float(hit["distance"])
        )
        for hit in vector_hits
    }
    keyword_scores: dict[int, float] = {
        int(hit["id"]): float(hit.get("keyword_score") or hit.get("rank") or 0.0)
        for hit in keyword_hits
    }
    norm_vector = _min_max(vector_scores)
    norm_keyword = _min_max(keyword_scores)

    vector_by_id = {int(hit["id"]): hit for hit in vector_hits}
    keyword_by_id = {int(hit["id"]): hit for hit in keyword_hits}

    results: list[dict] = []
    for job_id in {*vector_by_id, *keyword_by_id}:
        vector_hit = vector_by_id.get(job_id)
        keyword_hit = keyword_by_id.get(job_id)
        in_vector = job_id in norm_vector
        in_keyword = job_id in norm_keyword
        score = (
            vector_weight * norm_vector.get(job_id, 0.0)
            + keyword_weight * norm_keyword.get(job_id, 0.0)
        )
        base = dict(vector_hit or keyword_hit or {})
        base["distance"] = vector_hit.get("distance") if vector_hit else None
        base["vector_similarity"] = (
            vector_hit.get("vector_similarity")
            if vector_hit and vector_hit.get("vector_similarity") is not None
            else (
                1.0 - float(vector_hit["distance"])
                if vector_hit and vector_hit.get("distance") is not None
                else None
            )
        )
        base["keyword_score"] = (
            keyword_hit.get("keyword_score")
            if keyword_hit and keyword_hit.get("keyword_score") is not None
            else (keyword_hit.get("rank") if keyword_hit else None)
        )
        base["vector_rank"] = vector_hit.get("vector_rank") if vector_hit else None
        base["keyword_rank"] = keyword_hit.get("keyword_rank") if keyword_hit else None
        base["source"] = (
            "hybrid" if in_vector and in_keyword else ("vector" if in_vector else "keyword")
        )
        base["score"] = round(score, 6)
        results.append(base)

    results.sort(key=lambda item: (-item["score"], item["id"]))
    return results[: max(1, top_k)]


def merge_hits_rrf(
    vector_hits: list[dict],
    keyword_hits: list[dict],
    *,
    vector_weight: float,
    keyword_weight: float,
    top_k: int,
    rrf_k: int = 60,
) -> list[dict]:
    """RRF：只看两路排名，不比较向量相似度与 ts_rank 的绝对量纲。

    ``score = vector_weight / (k + rank_v) + keyword_weight / (k + rank_k)``；
    缺失某一路的候选只拿另一路的分。输出字段与旧融合保持一致，调用方只认
    ``score`` 排序即可。
    """
    k = max(1, int(rrf_k))
    vector_by_id = {int(hit["id"]): hit for hit in vector_hits}
    keyword_by_id = {int(hit["id"]): hit for hit in keyword_hits}
    all_ids = {*vector_by_id, *keyword_by_id}

    results: list[dict] = []
    for job_id in all_ids:
        vector_hit = vector_by_id.get(job_id)
        keyword_hit = keyword_by_id.get(job_id)
        vector_rank = vector_hit.get("vector_rank") if vector_hit else None
        keyword_rank = keyword_hit.get("keyword_rank") if keyword_hit else None
        score = 0.0
        if vector_rank:
            score += vector_weight / (k + int(vector_rank))
        if keyword_rank:
            score += keyword_weight / (k + int(keyword_rank))

        base = dict(vector_hit or keyword_hit or {})
        base["distance"] = vector_hit.get("distance") if vector_hit else None
        base["vector_similarity"] = (
            vector_hit.get("vector_similarity")
            if vector_hit and vector_hit.get("vector_similarity") is not None
            else (
                1.0 - float(vector_hit["distance"])
                if vector_hit and vector_hit.get("distance") is not None
                else None
            )
        )
        base["keyword_score"] = (
            keyword_hit.get("keyword_score")
            if keyword_hit and keyword_hit.get("keyword_score") is not None
            else (keyword_hit.get("rank") if keyword_hit else None)
        )
        base["vector_rank"] = vector_rank
        base["keyword_rank"] = keyword_rank
        base["source"] = (
            "hybrid" if vector_hit and keyword_hit else ("vector" if vector_hit else "keyword")
        )
        base["score"] = round(score, 8)
        results.append(base)

    results.sort(key=lambda item: (-item["score"], item["id"]))
    return results[: max(1, top_k)]


def _min_max(scores: dict[int, float]) -> dict[int, float]:
    """把一路分数归一化到 [0,1]；全同分 → 全部 1.0。"""
    if not scores:
        return {}
    values = list(scores.values())
    low, high = min(values), max(values)
    if high == low:
        return {key: 1.0 for key in scores}
    span = high - low
    return {key: (value - low) / span for key, value in scores.items()}


async def _vector_search(
    session: AsyncSession,
    query: str,
    vector: list[float],
    top_k: int,
    category: str | None,
    max_distance: float | None,
) -> list[dict]:
    distance_expr = CareerKnowledge.embedding.cosine_distance(vector)
    stmt = (
        select(CareerKnowledge, distance_expr.label("distance"))
        .order_by(distance_expr)
        .limit(top_k)
    )
    if category:
        stmt = stmt.where(CareerKnowledge.category == category)

    rows = (await session.execute(stmt)).all()
    hits: list[dict] = []
    for knowledge, distance in rows:
        if max_distance is not None and float(distance) > max_distance:
            continue
        hit = _hit(knowledge, distance=float(distance), source="vector")
        hit["vector_rank"] = len(hits) + 1
        hits.append(hit)
    logger.info("Knowledge vector search | query={!r:.60} | hits={}", query, len(hits))
    return hits


async def _keyword_search_in_session(
    session: AsyncSession,
    query: str,
    top_k: int,
    category: str | None,
) -> list[dict]:
    tsquery_text = to_tsquery_string(query)
    if not tsquery_text:
        return []

    tsquery = func.plainto_tsquery("simple", tsquery_text)
    rank_expr = func.ts_rank(CareerKnowledge.tsv, tsquery)
    stmt = (
        select(CareerKnowledge, rank_expr.label("rank"))
        .where(CareerKnowledge.tsv.op("@@")(tsquery))
        .order_by(rank_expr.desc(), CareerKnowledge.id.asc())
        .limit(top_k)
    )
    if category:
        stmt = stmt.where(CareerKnowledge.category == category)

    rows = (await session.execute(stmt)).all()
    hits: list[dict] = []
    for knowledge, rank in rows:
        hit = _hit(knowledge, distance=None, source="keyword")
        hit["keyword_score"] = float(rank)
        hit["keyword_rank"] = len(hits) + 1
        hits.append(hit)
    logger.info(
        "Knowledge keyword search | query={!r:.60} | tokens={!r:.80} | hits={}",
        query,
        tsquery_text,
        len(hits),
    )
    return hits


# 兼容既有内部名字（有测试/调用点按老路径 import）
_search_in_session = _vector_search

__all__ = [
    "KEYWORD_OVERFETCH",
    "keyword_search",
    "knowledge_count",
    "merge_hits",
    "merge_hits_rrf",
    "search_knowledge",
]
