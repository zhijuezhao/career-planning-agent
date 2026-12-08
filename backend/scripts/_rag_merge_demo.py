r"""RAG 混合检索合并逻辑 —— 纯函数实验台（不需要数据库、不需要 embedding API）。

用途：观察 merge_hits 在「两路召回 → 各自归一化 → 加权 → 排序」四步里，
权重变化如何改变最终排名。

跑法：
    cd D:\code\Qoder\student job agent\backend
    D:\python\python.exe scripts\_rag_merge_demo.py

改这里就能做实验：
    VECTOR_HITS / KEYWORD_HITS  —— 换掉两路候选
    WEIGHTS                     —— 换权重组
"""

from __future__ import annotations

from app.core.rag.retriever import _min_max, merge_hits

# ---- 实验数据 ----
# 向量路：distance 越小越相似，代码里会转成 similarity = 1 - distance
VECTOR_HITS = [
    {"id": 1, "title": "A", "distance": 0.10},  # sim 0.90
    {"id": 2, "title": "B", "distance": 0.30},  # sim 0.70
    {"id": 3, "title": "C", "distance": 0.50},  # sim 0.50
]

# 关键词路：rank 是 PostgreSQL ts_rank 的原始值，量纲和余弦相似度完全不同
KEYWORD_HITS = [
    {"id": 2, "title": "B", "rank": 0.8},
    {"id": 3, "title": "C", "rank": 0.4},
    {"id": 4, "title": "D", "rank": 0.9},
]

# 权重组：按 (向量权重, 关键词权重) 依次跑
WEIGHTS = [(0.5, 0.5), (0.2, 0.8), (0.9, 0.1)]


def main() -> None:
    print("=" * 78)
    print("第一步：原始分数 → 各自 min-max 归一化")
    print("=" * 78)
    vector_scores = {h["id"]: 1.0 - h["distance"] for h in VECTOR_HITS}
    keyword_scores = {h["id"]: h["rank"] for h in KEYWORD_HITS}
    print(f"向量原始相似度 : {vector_scores}")
    print(f"向量归一化后   : {_min_max(vector_scores)}")
    print(f"关键词原始 rank: {keyword_scores}")
    print(f"关键词归一化后 : {_min_max(keyword_scores)}")

    print()
    print("=" * 78)
    print("第二步：加权合并 + 排序（权重变了，赢家就变了）")
    print("=" * 78)
    for vw, kw in WEIGHTS:
        out = merge_hits(
            VECTOR_HITS,
            KEYWORD_HITS,
            vector_weight=vw,
            keyword_weight=kw,
            top_k=4,
        )
        order = "  >  ".join(
            f"{h['title']}(score={h['score']:.2f}, {h['source']})" for h in out
        )
        print(f"\n[vw={vw:.1f} / kw={kw:.1f}]")
        print(f"  {order}")

    print()
    print("=" * 78)
    print("第三步：边界情况 —— 全同分")
    print("=" * 78)
    print(f"输入 {{1: 0.5, 2: 0.5}} → {_min_max({1: 0.5, 2: 0.5})}   (不是 0，而是全 1.0)")
    print(f"输入 {{1: 0.5}}          → {_min_max({1: 0.5})}   (单条结果也是 1.0)")


if __name__ == "__main__":
    main()
