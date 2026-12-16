"""RAG 审核用实测脚本：验证关键词路 AND 语义、0.55 门槛的实际影响、降级行为。

只读，不写库。用法：
    cd backend
    $env:PYTHONPATH='D:\\code\\Qoder\\student job agent\backend'
    D:\\python\\python.exe scripts\\_audit_rag.py
"""

from __future__ import annotations

import asyncio

from app.core.rag.embeddings import aembed_query
from app.core.rag.retriever import (
    _vector_search,
    keyword_search,
    knowledge_count,
    search_knowledge,
)
from app.core.rag.text import tokenize
from app.infrastructure.database import async_session_factory

QUERIES = [
    "销售岗位需要什么能力",
    "想进游戏行业",
    "游戏行业",
    "AI应用开发需要学什么",
    "后端开发",
    "客服",
]


async def main() -> None:
    async with async_session_factory() as session:
        total = await knowledge_count(session)
    print(f"知识库条数: {total}\n")

    for q in QUERIES:
        print("=" * 70)
        print(f"query: {q}")
        print(f"  tokenize -> {tokenize(q)}")

        kw = await keyword_search(q, top_k=10)
        print(f"  关键词路命中: {len(kw)} 条 | titles={[h['title'] for h in kw[:5]]}")

        diag: dict = {}
        hits = await search_knowledge(q, top_k=5, diagnostics=diag)
        print(f"  hybrid 返回: {len(hits)} 条 | diag={diag}")
        for h in hits[:5]:
            print(
                f"    - {h['title']!r} source={h['source']} "
                f"score={h['score']} sim={h['vector_similarity']} "
                f"vrank={h['vector_rank']} krank={h['keyword_rank']}"
            )

        # 单独看向量路的相似度分布与 0.55 门槛影响
        try:
            vec = await aembed_query(q)
            async with async_session_factory() as session:
                vh = await _vector_search(session, q, vec, top_k=10, category=None, max_distance=None)
            sims = [round(h["vector_similarity"], 3) for h in vh]
            passed = [s for s in sims if s >= 0.55]
            print(f"  向量路 top10 相似度: {sims}")
            print(f"  其中 >=0.55 门槛的: {len(passed)} 条")
        except Exception as exc:  # noqa: BLE001
            print(f"  [embedding 不可用] {type(exc).__name__}: {exc}")
        print()


if __name__ == "__main__":
    asyncio.run(main())
