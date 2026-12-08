r"""RAG 检索评测 + 权重网格搜索。

为什么要有这个脚本
------------------
`hybrid_vector_weight` 默认 0.7 是拍的。没有标注集，"调参"就是玄学，
面试问"你怎么知道 0.7 比 0.5 好"就答不出。

设计
----
- 20 条 query 分三类：精确名 / 技能词 / 宽泛意图
- 每条标注期望命中的 title（宽泛意图给集合，命中任一即算）
- query 向量只算一次，9 组权重复用同一批候选 → 20 次 embedding 调用而非 180 次
- 指标：Hit@1（最严）、Recall@3（主指标，模型实际只用 top5）、MRR@5（看排序质量）

用法
----
    cd D:\code\Qoder\student job agent\backend
    D:\python\python.exe scripts\rag_eval.py
"""

from __future__ import annotations

import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.core.rag.embeddings import aembed_query  # noqa: E402
from app.core.rag.retriever import (  # noqa: E402
    KEYWORD_OVERFETCH,
    _keyword_search_in_session,
    _vector_search,
    merge_hits,
)
from app.infrastructure.database import async_session_factory  # noqa: E402

TOP_K = 5

#: type: exact=岗位名直问 / skill=技能词 / intent=宽泛意图
CASES: list[dict] = [
    # ---- A 精确名（期望唯一） ----
    {"q": "前端开发岗位要求", "expect": ["前端开发"], "type": "exact"},
    {"q": "Java 开发要会什么", "expect": ["Java"], "type": "exact"},
    {"q": "软件测试的工作内容", "expect": ["软件测试"], "type": "exact"},
    {"q": "BD经理是做什么的", "expect": ["BD经理"], "type": "exact"},
    {"q": "日语翻译岗位", "expect": ["日语翻译"], "type": "exact"},
    {"q": "知识产权专利代理", "expect": ["知识产权/专利代理"], "type": "exact"},
    # ---- B 技能词（期望唯一） ----
    {"q": "需要掌握 Spring 和 MyBatis", "expect": ["Java"], "type": "skill"},
    {"q": "要求会 React 和 Vue", "expect": ["前端开发"], "type": "skill"},
    {"q": "熟悉 Linux 和数据结构", "expect": ["C/C++"], "type": "skill"},
    {"q": "会写测试用例做功能测试", "expect": ["软件测试"], "type": "skill"},
    {"q": "需要地推陌拜拉新能力", "expect": ["APP推广"], "type": "skill"},
    {"q": "要求英语笔译能力", "expect": ["英语翻译"], "type": "skill"},
    {"q": "熟悉专利检索和申请流程", "expect": ["知识产权/专利代理"], "type": "skill"},
    {"q": "需要项目管理和团队管理能力", "expect": ["储备干部", "项目经理/主管", "管培生/储备干部"], "type": "skill"},
    # ---- C 宽泛意图（集合，命中任一即算） ----
    {"q": "我想做销售有哪些岗位", "expect": ["电话销售", "网络销售", "销售助理"], "type": "intent"},
    {"q": "不想写代码有什么技术相关岗位", "expect": ["技术支持工程师", "实施工程师", "软件测试"], "type": "intent"},
    {"q": "刚毕业想做管理方向", "expect": ["储备干部", "储备经理人", "管培生/储备干部"], "type": "intent"},
    {"q": "想进游戏行业", "expect": ["游戏运营", "游戏推广"], "type": "intent"},
    {"q": "想做法务相关", "expect": ["律师", "律师助理", "法务专员/助理"], "type": "intent"},
    {"q": "客服类岗位有哪些", "expect": ["售后客服", "电话客服", "网络客服"], "type": "intent"},
]

WEIGHTS = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]


def score_case(titles: list[str], expect: list[str]) -> tuple[int, int, float]:
    """返回 (hit@1, recall@3, reciprocal_rank)。"""
    hit1 = 1 if titles and titles[0] in expect else 0
    recall3 = 1 if any(t in expect for t in titles[:3]) else 0
    rr = 0.0
    for i, title in enumerate(titles[:TOP_K], 1):
        if title in expect:
            rr = 1.0 / i
            break
    return hit1, recall3, rr


async def run_weights(vectors: dict[str, list[float]], vw: float) -> dict:
    kw = round(1.0 - vw, 2)
    totals = {"hit1": 0, "recall3": 0, "mrr": 0.0}
    by_type: dict[str, dict] = {}
    misses: list[tuple[str, list[str], list[str]]] = []

    async with async_session_factory() as session:
        for case in CASES:
            q = case["q"]
            v_hits = await _vector_search(
                session, q, vectors[q], TOP_K * KEYWORD_OVERFETCH, None, None
            )
            k_hits = await _keyword_search_in_session(
                session, q, TOP_K * KEYWORD_OVERFETCH, None
            )
            merged = merge_hits(
                v_hits, k_hits, vector_weight=vw, keyword_weight=kw, top_k=TOP_K
            )
            titles = [h["title"] for h in merged]
            hit1, recall3, rr = score_case(titles, case["expect"])

            totals["hit1"] += hit1
            totals["recall3"] += recall3
            totals["mrr"] += rr

            bucket = by_type.setdefault(case["type"], {"hit1": 0, "recall3": 0, "n": 0, "mrr": 0.0})
            bucket["hit1"] += hit1
            bucket["recall3"] += recall3
            bucket["mrr"] += rr
            bucket["n"] += 1

            if not recall3:
                misses.append((q, case["expect"], titles[:3]))

    n = len(CASES)
    return {
        "vw": vw,
        "kw": kw,
        "hit1": totals["hit1"] / n,
        "recall3": totals["recall3"] / n,
        "mrr": totals["mrr"] / n,
        "by_type": by_type,
        "misses": misses,
    }


async def run_single_mode(vectors: dict[str, list[float]], mode: str) -> dict:
    """单路对照：vector-only / keyword-only / hybrid(0.7/0.3)。"""
    totals = {"hit1": 0, "recall3": 0, "mrr": 0.0}
    async with async_session_factory() as session:
        for case in CASES:
            q = case["q"]
            v_hits = await _vector_search(
                session, q, vectors[q], TOP_K * KEYWORD_OVERFETCH, None, None
            )
            k_hits = await _keyword_search_in_session(
                session, q, TOP_K * KEYWORD_OVERFETCH, None
            )
            if mode == "vector":
                merged = v_hits[:TOP_K]
            elif mode == "keyword":
                merged = k_hits[:TOP_K]
            else:
                merged = merge_hits(
                    v_hits, k_hits, vector_weight=0.7, keyword_weight=0.3, top_k=TOP_K
                )
            titles = [h["title"] for h in merged]
            hit1, recall3, rr = score_case(titles, case["expect"])
            totals["hit1"] += hit1
            totals["recall3"] += recall3
            totals["mrr"] += rr
    n = len(CASES)
    return {
        "mode": mode,
        "hit1": totals["hit1"] / n,
        "recall3": totals["recall3"] / n,
        "mrr": totals["mrr"] / n,
    }


async def main() -> None:
    queries = [c["q"] for c in CASES]
    print(f"评测集 {len(CASES)} 条 | 预计算 query 向量 ...")
    vectors: dict[str, list[float]] = {}
    for q in queries:
        vectors[q] = await aembed_query(q)
    print(f"向量就绪（{len(vectors)} 条）\n")

    results = []
    for vw in WEIGHTS:
        r = await run_weights(vectors, vw)
        results.append(r)
        print(
            f"vw={vw:.1f} kw={r['kw']:.1f} | Hit@1={r['hit1']:.3f} "
            f"Recall@3={r['recall3']:.3f} MRR@5={r['mrr']:.3f}"
        )

    best = max(results, key=lambda r: (r["recall3"], r["mrr"], r["hit1"]))
    print("\n" + "=" * 72)
    print(f"最佳权重：vector={best['vw']:.1f} keyword={best['kw']:.1f} "
          f"| Recall@3={best['recall3']:.3f} MRR@5={best['mrr']:.3f}")
    print("=" * 72)

    print("\n按类型拆分（最佳权重）")
    for name, b in best["by_type"].items():
        print(f"  {name:<7} n={b['n']:<2} Hit@1={b['hit1'] / b['n']:.2f} "
              f"Recall@3={b['recall3'] / b['n']:.2f} MRR={b['mrr'] / b['n']:.3f}")

    if best["misses"]:
        print("\n未命中（Recall@3 = 0）的 case：")
        for q, expect, got in best["misses"]:
            print(f"  [{q}] 期望 {expect} 实际 {got}")
    else:
        print("\n所有 case 均命中 Recall@3。")

    print("\n" + "=" * 72)
    print("单路对照（同一评测集）")
    print("=" * 72)
    for mode in ("vector", "keyword", "hybrid"):
        m = await run_single_mode(vectors, mode)
        print(f"  {m['mode']:<8} Hit@1={m['hit1']:.3f} Recall@3={m['recall3']:.3f} MRR@5={m['mrr']:.3f}")


if __name__ == "__main__":
    asyncio.run(main())
