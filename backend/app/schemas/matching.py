from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class MatchAnalysis(BaseModel):
    vector_similarity: float
    #: 六维加权得分；**None = 本轮没有任何可比维度**（学生六维全空或岗位无画像），
    #: 此时匹配降级为纯向量相似度（2026-10-25 十分制 / 评审 R4）。
    dimension_score: float | None
    dimension_matches: dict
    weights_used: dict
    #: 被跳过的维度 → 原因（`user_missing` / `job_missing`）。
    #: 缺维**不计 0 分**，而是在剩余维度上重新归一权重。
    dimension_skipped: dict[str, str] = {}
    #: 两侧画像量程（rubric_version）不一致 —— 只有关掉严格模式时才会出现在结果里
    scale_mismatch: bool | None = None
    #: 降级为纯向量时的一句话说明
    dimension_note: str | None = None
    # ── 匹配兜底（2026-10-24）───────────────────────────────────────────────
    #: 这条结果是哪一级兜底产出的（`relaxed_distance` / `rule_only` / `catalog`）；
    #: 主路径正常命中时为 None。前端/管理端据此决定要不要显示提示条。
    fallback: str | None = None
    #: 给用户看的一句话解释（为什么降级、分数上限为什么更低）
    fallback_note: str | None = None
    #: B5 技能维度的命中情况（命中率、命中/缺失技能、权重或跳过原因）
    skill_match: dict | None = None
    #: 技能维度未计入时的原始分数（有 `skill_match` 才可能出现）
    base_score: float | None = None


class MatchResultItem(BaseModel):
    job_profile_id: int
    match_score: float
    #: 余弦距离。兜底结果没有向量距离 → 用 `NO_VECTOR_DISTANCE`(1.0) 作哨兵值。
    distance: float
    analysis: MatchAnalysis
    # ── 岗位二级树（2026-12-16）：命中细分画像后带出它所属的大类 ──────────
    job_title: str | None = None
    category_title: str | None = None
    specialty_title: str | None = None
    #: 树路径 `[大类, 细分]`；没有大类时只有细分
    path: list[str] = []


class MatchRunRequest(BaseModel):
    profile_snapshot_id: int
    top_k: int = 10
    # 0.65 依据实测（R-11.6）：当前 embedding provider(dashscope text-embedding-v4) 下，
    # 用户快照与岗位向量的余弦距离集中在 0.579~0.59，原默认 0.5 会导致零命中。
    max_distance: float = 0.65


class MatchRunResponse(BaseModel):
    user_id: int
    profile_snapshot_id: int
    total: int
    results: list[MatchResultItem]
    #: 本轮是否走了兜底、走的是哪一级（None = 主路径正常命中）。
    #: 学生端可用它显示「本次为降级匹配」的提示；管理端可统计兜底率。
    fallback: str | None = None
    #: 严格模式拒绝：两侧画像量程不一致（旧 1–5 vs 新 1–10）→ 本轮**不出结果**，
    #: 前端应提示"请重建画像后再匹配"（2026-10-25 十分制）。
    scale_mismatch: bool = False
    #: 给用户看的一句话（`scale_mismatch=True` 时必有）
    message: str | None = None


class MatchRecordItem(BaseModel):
    """已落库的一条匹配明细（同一快照重复匹配会覆盖上一轮）。"""

    job_profile_id: int
    #: 岗位标题（join job_profiles；岗位被删时理论上不会有孤儿行，CASCADE 已处理）
    job_title: str | None = None
    #: 0~1 的匹配分；单条失败时可能为 None
    score: float | None = None
    rank: int
    status: str
    analysis: dict | None = None
    rubric_version: str | None = None
    matched_at: datetime | None = None
    #: 岗位二级树：大类 / 细分 / 路径 `[大类, 细分]`
    category_title: str | None = None
    specialty_title: str | None = None
    path: list[str] = []


class MatchRecordListResponse(BaseModel):
    profile_snapshot_id: int
    total: int
    items: list[MatchRecordItem]
