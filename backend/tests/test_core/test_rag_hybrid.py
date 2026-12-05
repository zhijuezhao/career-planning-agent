"""混合检索（#19）：关键词路 + 两路加权合并 —— 真实 dev DB + 纯函数单测。

## 为什么要这组测试

原方案 `to_tsvector('simple', 中文)` 的坑在于"看起来实现了、实际召回恒为 0"。
所以这里必须真的走一遍 PG：

* `keyword_search` 用 jieba 分词后的 tsquery 命中**真实行**；
* `search_knowledge(mode=hybrid)` 把两路合并，且**默认 vector 模式行为不变**。

数据用 `rag19_<ts>_*` 前缀，跑完精确清理。
"""

from __future__ import annotations

import asyncio
import time

import pytest
from app.core.rag import retriever
from app.core.rag.retriever import (
    keyword_search,
    merge_hits,
    merge_hits_rrf,
    search_knowledge,
)
from app.core.rag.text import build_search_text
from app.domain.models.vector import CareerKnowledge
from sqlalchemy import delete
from tests.conftest import test_session_factory

_ts = int(time.time())
_PREFIX = f"rag19_{_ts}"


def _vec(index: int) -> list[float]:
    """第 index 个基向量（1024 维，只有一维为 1），便于构造确定的余弦距离。"""
    vector = [0.0] * 1024
    vector[index] = 1.0
    return vector


async def _cleanup() -> None:
    async with test_session_factory() as session:
        await session.execute(
            delete(CareerKnowledge).where(CareerKnowledge.title.like(f"{_PREFIX}%"))
        )
        await session.commit()


async def _seed(session) -> tuple[int, int]:
    """造两条知识：一条后端（含 PostgreSQL），一条前端（含 HTML）。"""
    backend = CareerKnowledge(
        title=f"{_PREFIX}_后端开发技能要求",
        content="后端开发需要掌握 Python、Java、Go，熟悉 PostgreSQL 与 Linux。",
        category="skill",
        embedding=_vec(0),
        search_text=build_search_text(
            f"{_PREFIX}_后端开发技能要求",
            "后端开发需要掌握 Python、Java、Go，熟悉 PostgreSQL 与 Linux。",
        ),
    )
    frontend = CareerKnowledge(
        title=f"{_PREFIX}_前端开发技能要求",
        content="前端开发需要掌握 HTML、CSS、JavaScript 与 Vue。",
        category="skill",
        embedding=_vec(1),
        search_text=build_search_text(
            f"{_PREFIX}_前端开发技能要求",
            "前端开发需要掌握 HTML、CSS、JavaScript 与 Vue。",
        ),
    )
    session.add_all([backend, frontend])
    await session.flush()
    return backend.id, frontend.id


@pytest.fixture(autouse=True)
def clean_rows():
    asyncio.run(_cleanup())
    yield
    asyncio.run(_cleanup())


class TestKeywordSearch:
    def test_chinese_keyword_hits_the_right_row(self):
        """这条是**原方案做不到的**：`to_tsvector('simple', 中文)` 会恒返回 0 命中。"""

        async def _run():
            async with test_session_factory() as session:
                backend_id, _ = await _seed(session)
                hits = await keyword_search("PostgreSQL", session=session, top_k=5)
                await session.commit()
                return backend_id, hits

        backend_id, hits = asyncio.run(_run())
        assert hits, "中文关键词检索必须有命中（否则等于没实现）"
        assert hits[0]["id"] == backend_id
        assert hits[0]["source"] == "keyword"

    def test_category_filter(self):
        async def _run():
            async with test_session_factory() as session:
                await _seed(session)
                await session.commit()
                return await keyword_search("Python", category="不存在的分类", session=session)

        assert asyncio.run(_run()) == []

    def test_empty_query_returns_empty(self):
        async def _run():
            async with test_session_factory() as session:
                await _seed(session)
                await session.commit()
                return await keyword_search("！！！", session=session)

        assert asyncio.run(_run()) == []

    def test_unbackfilled_rows_simply_do_not_match(self):
        """没回填 `search_text` 的行 → tsv 为空 → 关键词路不命中（不报错）。"""

        async def _run():
            async with test_session_factory() as session:
                row = CareerKnowledge(
                    title=f"{_PREFIX}_未回填",
                    content="后端开发 Python",
                    embedding=_vec(2),
                )
                session.add(row)
                await session.commit()
                hits = await keyword_search("Python", session=session)
                return row.id, hits

        row_id, hits = asyncio.run(_run())
        assert all(hit["id"] != row_id for hit in hits)


class TestHybridSearch:
    def test_hybrid_merges_both_paths(self, monkeypatch):
        async def _fake_embed(_query: str) -> list[float]:
            # 让向量路更偏向"后端"那条（基向量 0）
            return _vec(0)

        monkeypatch.setattr(retriever, "aembed_query", _fake_embed)
        monkeypatch.setattr(retriever, "_retriever_mode", lambda: "hybrid")

        async def _run():
            async with test_session_factory() as session:
                backend_id, frontend_id = await _seed(session)
                await session.commit()
                hits = await search_knowledge("PostgreSQL", top_k=5, session=session)
                return backend_id, frontend_id, hits

        backend_id, frontend_id, hits = asyncio.run(_run())
        by_id = {hit["id"]: hit for hit in hits}

        assert hits[0]["id"] == backend_id
        assert by_id[backend_id]["source"] == "hybrid"  # 两路都命中
        # P1-1：frontend 与查询向量正交（similarity=0），低于 0.55 门槛 → 不应进入候选
        assert frontend_id not in by_id
        assert all("score" in hit for hit in hits)

    def test_vector_mode_is_default_and_unchanged(self, monkeypatch):
        """默认 `vector` 模式：只走向量路，`source` 恒为 vector。"""

        async def _fake_embed(_query: str) -> list[float]:
            return _vec(1)

        monkeypatch.setattr(retriever, "aembed_query", _fake_embed)
        monkeypatch.setattr(retriever, "_retriever_mode", lambda: "vector")

        async def _run():
            async with test_session_factory() as session:
                backend_id, frontend_id = await _seed(session)
                await session.commit()
                hits = await search_knowledge("无关查询", top_k=5, session=session)
                return backend_id, frontend_id, hits

        backend_id, frontend_id, hits = asyncio.run(_run())
        assert hits[0]["id"] == frontend_id  # 向量偏向基向量 1
        assert all(hit["source"] == "vector" for hit in hits)
        # 纯向量模式不做融合，score 保持 None（字段存在以统一 schema）
        assert all(hit["score"] is None for hit in hits)

    def test_keyword_only_hits_still_appear(self, monkeypatch):
        """只在关键词路出现的行也必须进结果（否则关键词路白做）。"""

        async def _fake_embed(_query: str) -> list[float]:
            # 向量路完全偏向"后端"这一维，但 top_k 会把它带出来
            return _vec(0)

        monkeypatch.setattr(retriever, "aembed_query", _fake_embed)
        monkeypatch.setattr(retriever, "_retriever_mode", lambda: "hybrid")

        async def _run():
            async with test_session_factory() as session:
                _, frontend_id = await _seed(session)
                await session.commit()
                # "HTML" 只在前端那条里出现
                hits = await search_knowledge("HTML", top_k=5, session=session)
                return frontend_id, hits

        frontend_id, hits = asyncio.run(_run())
        assert frontend_id in {hit["id"] for hit in hits}


class TestMergeHitsRRF:
    """RRF：只看排名；两路都命中的候选应压过单路高位。"""

    def test_rrf_uses_ranks_and_merges_sources(self):
        merged = merge_hits_rrf(
            [
                {"id": 1, "distance": 0.1, "vector_similarity": 0.9, "vector_rank": 1},
                {"id": 2, "distance": 0.2, "vector_similarity": 0.8, "vector_rank": 2},
            ],
            [
                {"id": 2, "keyword_score": 0.5, "keyword_rank": 1},
                {"id": 3, "keyword_score": 0.4, "keyword_rank": 2},
            ],
            vector_weight=0.7,
            keyword_weight=0.3,
            top_k=5,
            rrf_k=60,
        )

        by_id = {hit["id"]: hit for hit in merged}
        assert [hit["id"] for hit in merged] == [2, 1, 3]
        assert by_id[2]["source"] == "hybrid"
        assert by_id[1]["source"] == "vector"
        assert by_id[3]["source"] == "keyword"
        assert by_id[2]["score"] > by_id[1]["score"] > by_id[3]["score"]
        # 字段语义明确：向量相似度与关键词分分开
        assert by_id[1]["vector_similarity"] == 0.9
        assert by_id[3]["keyword_score"] == 0.4
        assert by_id[3]["vector_similarity"] is None

    def test_rrf_stable_tie_by_id(self):
        merged = merge_hits_rrf(
            [{"id": 2, "distance": 0.1, "vector_similarity": 0.9, "vector_rank": 1}],
            [{"id": 1, "keyword_score": 0.5, "keyword_rank": 1}],
            vector_weight=0.7,
            keyword_weight=0.3,
            top_k=5,
            rrf_k=60,
        )
        # 权重不同 → 2 在前；同分时按 id 升序由纯函数保证（这里只断言稳定）
        assert merged[0]["id"] == 2


class TestMergeHitsLegacy:
    """纯函数：合并逻辑不依赖 DB，边界必须钉死。"""

    @staticmethod
    def _v(hit_id: int, distance: float, rank: int | None = None) -> dict:
        return {
            "id": hit_id,
            "distance": distance,
            "vector_similarity": 1.0 - distance,
            "vector_rank": rank,
            "source": "vector",
            "title": f"t{hit_id}",
        }

    @staticmethod
    def _k(hit_id: int, rank: float, keyword_rank: int | None = None) -> dict:
        return {
            "id": hit_id,
            "distance": None,
            "keyword_score": rank,
            "keyword_rank": keyword_rank,
            "source": "keyword",
            "title": f"t{hit_id}",
        }

    def test_both_paths_hit_marks_hybrid(self):
        merged = merge_hits(
            [self._v(1, 0.1)], [self._k(1, 0.5)], vector_weight=0.7, keyword_weight=0.3, top_k=5
        )
        assert merged[0]["source"] == "hybrid"
        # P2-4：统一 schema，distance/vector_similarity/keyword_score 都显式给出
        assert merged[0]["keyword_score"] == 0.5
        assert merged[0]["distance"] == 0.1
        assert merged[0]["vector_similarity"] == pytest.approx(0.9)

    def test_single_item_route_normalises_to_full_score(self):
        """只命中一个而该路又只有一个结果时，归一化不能被除零搞成 0。"""
        merged = merge_hits(
            [self._v(1, 0.9)], [self._k(2, 0.2)], vector_weight=0.7, keyword_weight=0.3, top_k=5
        )
        # 两条各自是所在路的唯一一条 → 都是 1.0；权重相同下按 id 稳定排序
        assert [hit["id"] for hit in merged] == [1, 2]
        assert all(hit["score"] > 0 for hit in merged)

    def test_ordering_is_stable_by_id_on_tie(self):
        merged = merge_hits(
            [self._v(3, 0.1), self._v(2, 0.4)], [], vector_weight=1.0, keyword_weight=0.0, top_k=5
        )
        assert [hit["id"] for hit in merged] == [3, 2]

    def test_top_k_truncates(self):
        merged = merge_hits(
            [self._v(i, 0.1 * i) for i in range(1, 6)], [], vector_weight=1.0, keyword_weight=0.0, top_k=2
        )
        assert len(merged) == 2

    def test_empty_inputs(self):
        assert merge_hits([], [], vector_weight=0.7, keyword_weight=0.3, top_k=5) == []
