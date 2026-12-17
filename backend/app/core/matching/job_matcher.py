from __future__ import annotations

from typing import Any

from loguru import logger
from sqlalchemy import select

from app.config import get_settings
from app.core.skills import match_skill_overlap
from app.domain.models.collect import JobFamily
from app.domain.models.dimension_score import DimensionScore
from app.domain.models.dimension_weight import DimensionWeight
from app.domain.models.job import JobProfile
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.models.vector import JobMatchEmbedding
from app.domain.services.job_query_service import extract_job_dimensions
from app.infrastructure.database import async_session_factory


def extract_key_skills(job: JobProfile) -> list[str]:
    """岗位的**关键技能**（画像里「专业技术能力」维度下的 `key_skills`）。

    B5（2026-10-03）用户要求「要 key_skills 参与人岗匹配」。为什么不能只靠
    `hard_skills`：抽取器的 `hard_skills` 是**逐条招聘**的产物，
    而 `key_skills` 是**综合画像**里精提过的核心技能清单（B4 的综合卡），
    粒度与"这个岗位到底要什么"更对得上。

    读取优先级：综合卡 `aggregate_card.core_skills`（B4 产物）→
    画像六维里的 `key_skills`（旧数据/未聚合时）。
    """
    card = job.aggregate_card if isinstance(job.aggregate_card, dict) else None
    if card:
        core = card.get("core_skills")
        if isinstance(core, list) and core:
            return [str(item) for item in core]

    intensity = job.requirement_intensity
    if isinstance(intensity, dict):
        technical = intensity.get("专业技术能力")
        if isinstance(technical, dict):
            skills = technical.get("key_skills")
            if isinstance(skills, list) and skills:
                return [str(item) for item in skills]
    return []


def build_job_text(job: JobProfile) -> str:
    """Build a text representation of a job profile for embedding.

    ⚠️ B5（2026-10-03）：**必须把 `key_skills` 也拼进来**。
    学生侧的向量文本本来就含 `hard_skills.tags`（见 `resume_agent/embedding_text.py`），
    而岗位侧此前只有抽取器那条招聘的技能 —— 两边口径不一致，
    综合出来的岗位核心技能（`key_skills`）**完全没进向量**，
    等于"技能匹配"只覆盖了 1 条招聘的技能。现在两边都过
    `core.skills.normalise_skills()`，同一件事不会再因为
    `Java开发` vs `Java` 而算成两个。
    """
    from app.core.skills import normalise_skills

    parts: list[str] = []

    if job.title:
        parts.append(f"岗位：{job.title}")
    if job.industry:
        parts.append(f"行业：{job.industry}")
    if job.level:
        parts.append(f"级别：{job.level}")

    # 综合卡的核心技能优先（已归约）；没有再回落到 hard_skills
    key_skills = normalise_skills(extract_key_skills(job))
    if key_skills:
        parts.append(f"核心技能：{'、'.join(key_skills)}")

    if job.hard_skills:
        if isinstance(job.hard_skills, dict):
            tags = normalise_skills(job.hard_skills.get("tags", []))
            bonus = normalise_skills(job.hard_skills.get("bonus_tags", []))
            if tags:
                parts.append(f"技能要求：{'、'.join(tags)}")
            if bonus:
                parts.append(f"加分技能：{'、'.join(bonus)}")
        elif isinstance(job.hard_skills, list):
            tags = normalise_skills(job.hard_skills)
            if tags:
                parts.append(f"技能要求：{'、'.join(tags)}")

    if job.soft_skills:
        if isinstance(job.soft_skills, dict):
            tags = job.soft_skills.get("tags", [])
            if tags:
                parts.append(f"软技能：{'、'.join(tags)}")
        elif isinstance(job.soft_skills, list):
            parts.append(f"软技能：{'、'.join(job.soft_skills)}")

    if job.salary_range:
        parts.append(f"薪资：{job.salary_range}")
    if job.education_requirement:
        parts.append(f"学历要求：{job.education_requirement}")
    if job.experience_requirement:
        parts.append(f"经验要求：{job.experience_requirement}")

    if job.requirement_intensity:
        if isinstance(job.requirement_intensity, dict):
            dims = []
            for key, val in job.requirement_intensity.items():
                if isinstance(val, dict):
                    score = val.get("score", 0)
                    dims.append(f"{key}({score})")
                else:
                    dims.append(f"{key}({val})")
            if dims:
                parts.append(f"能力要求：{'、'.join(dims)}")

    if job.summary:
        parts.append(f"岗位描述：{job.summary}")

    return "\n".join(parts)


async def embed_job(
    job_profile_id: int,
    session=None,
) -> JobMatchEmbedding | None:
    """Generate and store embedding for a job profile.

    Args:
        job_profile_id: ID of the job profile to embed.
        session: Optional injected session (for testing).

    Returns:
        The created JobMatchEmbedding or None on failure.
    """

    own_session = session is None
    if own_session:
        session = async_session_factory()

    try:
        if own_session:
            async with session:
                return await _do_embed_job(job_profile_id, session)
        return await _do_embed_job(job_profile_id, session)
    except Exception as exc:
        logger.warning("Job embedding failed | job_profile_id={} | error={}", job_profile_id, exc)
        return None


async def _do_embed_job(job_profile_id: int, session) -> JobMatchEmbedding | None:
    from app.core.llm.embeddings import get_embeddings

    result = await session.execute(
        select(JobProfile).where(JobProfile.id == job_profile_id)
    )
    job = result.scalar_one_or_none()
    if not job:
        return None

    content = build_job_text(job)
    if not content.strip():
        return None

    embeddings = get_embeddings()
    vector = await embeddings.aembed_query(content)

    # Check for existing embedding
    existing = await session.execute(
        select(JobMatchEmbedding).where(JobMatchEmbedding.job_profile_id == job_profile_id)
    )
    emb_record = existing.scalar_one_or_none()

    if emb_record:
        emb_record.content = content
        emb_record.embedding = vector
    else:
        emb_record = JobMatchEmbedding(
            job_profile_id=job_profile_id,
            content=content,
            embedding=vector,
        )
        session.add(emb_record)

    await session.commit()
    await session.refresh(emb_record)
    logger.info("Job embedding saved | job_profile_id={} | dims={}", job_profile_id, len(vector))
    return emb_record


async def search_jobs_by_vector(
    user_vector: list[float],
    top_k: int = 10,
    max_distance: float | None = None,
    session=None,
) -> list[dict[str, Any]]:
    """Search jobs by user profile vector using cosine distance.

    Args:
        user_vector: 1024-dim user profile embedding.
        top_k: Maximum number of results.
        max_distance: Optional distance cutoff (lower = more similar).
        session: Optional injected session.

    Returns:
        List of dicts with job_profile_id, distance, content.
    """
    own_session = session is None
    if own_session:
        session = async_session_factory()

    try:
        if own_session:
            async with session:
                return await _do_search(user_vector, top_k, max_distance, session)
        return await _do_search(user_vector, top_k, max_distance, session)
    except Exception as exc:
        logger.warning("Job search failed | error={}", exc)
        return []


async def _do_search(
    user_vector: list[float],
    top_k: int,
    max_distance: float | None,
    session,
) -> list[dict[str, Any]]:
    distance_expr = JobMatchEmbedding.embedding.cosine_distance(user_vector)

    stmt = (
        select(JobMatchEmbedding, distance_expr.label("distance"))
        .join(JobProfile, JobProfile.id == JobMatchEmbedding.job_profile_id)
        # 岗位二级树：向量匹配只在「细分画像」层比；大类汇总画像（node_type=category）不参与
        .where(JobProfile.node_type != "category")
        .order_by(distance_expr)
        .limit(top_k)
    )

    result = await session.execute(stmt)
    rows = result.all()

    hits: list[dict[str, Any]] = []
    for emb, distance in rows:
        dist_float = float(distance)
        if max_distance is not None and dist_float > max_distance:
            continue
        hits.append({
            "job_profile_id": emb.job_profile_id,
            "distance": dist_float,
            "content": emb.content,
        })

    return hits


async def get_dimension_scores(
    profile_type: str,
    profile_id: int,
    session=None,
) -> dict[str, float]:
    """Get dimension scores for a profile.

    Returns dict of {top_dimension: score}.

    ⚠️ **岗位侧已不再用它**（2026-09-27 P5 起）：岗位的六维读**画像**
    （`job_query_service.job_dimension_scores` ← `job_profiles.requirement_intensity`）。
    原因：`dimension_scores` 里 `profile_type='job'` 的行**全仓没有任何写入者**
    （唯一真实调用点写的是 `candidate`），所以这里对 job 永远返回 `{}` ——
    而 `compute_match_score` 会把"取不到分"当成"无要求=满匹配"，等于六维对比完全没参与。
    本函数保留给 `candidate`（以及历史读取），别再拿它读岗位。
    """
    own_session = session is None
    if own_session:
        session = async_session_factory()

    try:
        if own_session:
            async with session:
                return await _get_scores(profile_type, profile_id, session)
        return await _get_scores(profile_type, profile_id, session)
    except Exception as exc:
        logger.warning("Failed to get dimension scores | error={}", exc)
        return {}


async def _get_scores(profile_type: str, profile_id: int, session) -> dict[str, float]:
    result = await session.execute(
        select(DimensionScore).where(
            DimensionScore.profile_type == profile_type,
            DimensionScore.profile_id == profile_id,
        )
    )
    scores = result.scalars().all()

    dimension_scores: dict[str, float] = {}
    for s in scores:
        if s.sub_dimension == s.top_dimension or not s.sub_dimension:
            dimension_scores[s.top_dimension] = s.score
        else:
            # Aggregate sub-dimensions into top dimension
            if s.top_dimension not in dimension_scores:
                dimension_scores[s.top_dimension] = []
            dimension_scores[s.top_dimension].append(s.score)

    # Average sub-dimensions
    for key, val in dimension_scores.items():
        if isinstance(val, list):
            dimension_scores[key] = sum(val) / len(val) if val else 0.0

    return dimension_scores


async def get_dimension_weights(
    job_category: str,
    session=None,
) -> dict[str, float]:
    """Get dimension weights for a job category.

    Returns dict of {top_dimension: weight}.
    """
    own_session = session is None
    if own_session:
        session = async_session_factory()

    try:
        if own_session:
            async with session:
                return await _get_weights(job_category, session)
        return await _get_weights(job_category, session)
    except Exception as exc:
        logger.warning("Failed to get dimension weights | error={}", exc)
        return {}


async def _get_weights(job_category: str, session) -> dict[str, float]:
    result = await session.execute(
        select(DimensionWeight).where(DimensionWeight.job_category == job_category)
    )
    weights = result.scalars().all()
    return {w.top_dimension: w.weight for w in weights}


def compute_match_score(
    vector_score: float,
    user_dimension_scores: dict[str, float],
    job_dimension_scores: dict[str, float],
    weights: dict[str, float],
    *,
    skill_overlap: dict[str, Any] | None = None,
    skill_weight: float = 0.0,
) -> tuple[float, dict[str, Any]]:
    """Compute comprehensive match score combining vector similarity and dimension scores.

    Args:
        vector_score: Cosine distance from vector search (lower = better).
        user_dimension_scores: User's dimension scores {dimension: score}.
        job_dimension_scores: Job's dimension scores {dimension: score}.
        weights: Dimension weights {dimension: weight}.
        skill_overlap: B5 的技能命中情况（`core.skills.match_skill_overlap` 的产物）。
            为 None 时行为与改动前**逐字一致**。
        skill_weight: 技能维度的权重（0 = 不计入总分，只写进 analysis）。
            默认 0 保证既有调用方（含测试与历史快照）不受影响。

    Returns:
        Tuple of (final_score, analysis_dict).
    """
    # Convert distance to similarity (0-1 range, higher = better)
    vector_similarity = max(0.0, 1.0 - vector_score)

    # Compute dimension match score
    dimension_matches: dict[str, dict[str, float]] = {}
    weighted_sum = 0.0
    total_weight = 0.0

    all_dims = set(user_dimension_scores.keys()) | set(job_dimension_scores.keys())
    skipped: dict[str, str] = {}
    for dim in sorted(all_dims):
        raw_user = user_dimension_scores.get(dim)
        raw_job = job_dimension_scores.get(dim)
        weight = weights.get(dim, 1.0)

        # 任一侧缺这一维 → **跳过该维**（权重在剩余维度上重新归一），不按 0 分算。
        # 2026-10-25 评审 R4：否则"用户在补充面板声明暂时没有" = "能力为 0" = 重罚。
        if raw_user is None or raw_job is None:
            skipped[dim] = "job_missing" if raw_job is None else "user_missing"
            continue

        user_score = float(raw_user)
        job_score = float(raw_job)

        # Match score: how well user meets job requirement
        if job_score > 0:
            match_ratio = min(user_score / job_score, 1.0)
        else:
            match_ratio = 1.0  # No requirement = full match

        dimension_matches[dim] = {
            "user_score": user_score,
            "job_score": job_score,
            "weight": weight,
            "match_ratio": round(match_ratio, 3),
        }

        weighted_sum += match_ratio * weight
        total_weight += weight

    dimension_score: float | None = (
        weighted_sum / total_weight if total_weight > 0 else None
    )

    # Final score: weighted combination
    vector_weight = 0.4
    dimension_weight = 0.6
    if dimension_score is None:
        # 六维一个可比维度都没有（历史空快照）→ **降级为纯向量**，并在 analysis 说明
        base_score = vector_similarity
    else:
        base_score = vector_similarity * vector_weight + dimension_score * dimension_weight

    analysis: dict[str, Any] = {
        "vector_similarity": round(vector_similarity, 4),
        "dimension_score": (
            round(dimension_score, 4) if dimension_score is not None else None
        ),
        "dimension_matches": dimension_matches,
        "weights_used": weights,
        #: 哪些维度被跳过、为什么（job_missing / user_missing）。
        "dimension_skipped": skipped,
    }
    if dimension_score is None:
        analysis["dimension_note"] = "六维无可比维度，本轮降级为纯向量相似度"

    # ── B5（2026-10-03）：显式技能命中率 ────────────────────────────────────────
    # 用户要求「要 key_skills 参与人岗匹配」且「方案 A+B」：
    #   A 把 key_skills 拼进岗位向量（`build_job_text`）→ 负责**召回**；
    #   B 在这里额外算一项"技能命中率" → 负责**可解释**（学生端能看到差在哪）。
    #
    # 为什么按 `(1 - w)` 混合而不是加第三项权重再归一化：
    # 原公式里 vector 0.4 / dimension 0.6 的比例是既有契约（有历史快照与测试），
    # 直接改会让所有历史分数不可比。`w=0` 时与改动前**逐字一致**。
    final_score = base_score
    if skill_overlap:
        hit_ratio = float(skill_overlap.get("hit_ratio") or 0.0)
        if skill_weight > 0 and skill_overlap.get("job_total"):
            final_score = base_score * (1 - skill_weight) + hit_ratio * skill_weight
            analysis["skill_match"] = {**skill_overlap, "weight": skill_weight}
            analysis["base_score"] = round(base_score, 4)
        else:
            # 这一维不计分 —— 但**必须写明是哪种原因**，否则学生端会看到
            # "岗位未提取到核心技能" 却其实是权重配成了 0（两种情况的处置完全不同）。
            reason = (
                "技能维度权重为 0（MATCHING_SKILL_WEIGHT），只记录命中情况不计分"
                if skill_weight <= 0
                else "岗位未提取到核心技能，本维不计分"
            )
            analysis["skill_match"] = {**skill_overlap, "weight": 0.0, "skipped": reason}

    return round(final_score, 4), analysis


async def _load_family_map(session) -> dict[int, JobFamily]:
    rows = (await session.execute(select(JobFamily))).scalars().all()
    return {row.id: row for row in rows}


def _tree_fields(
    job_profile: JobProfile | None,
    fam_map: dict[int, JobFamily],
    parent_titles: dict[int, str | None] | None = None,
) -> dict[str, Any]:
    """岗位二级树的返回字段：命中细分画像后带出它所属的大类。

    返回 `job_title` / `category_title` / `specialty_title` / `path`：
    `path = [大类, 细分]`（没有大类时只有细分；都没有时为空）。
    优先级：画像所属细分族 → parent_id 指到的大类画像标题。
    """
    if job_profile is None:
        return {"job_title": None, "category_title": None, "specialty_title": None, "path": []}
    parent_titles = parent_titles or {}
    fam = fam_map.get(job_profile.family_id) if job_profile.family_id else None
    specialty = job_profile.title
    category: str | None = None
    if fam is not None:
        if int(fam.level or 2) == 1:
            # 画像直接挂在大类族下（少见）：大类名即族名
            category = fam.title
        else:
            specialty = fam.title or job_profile.title
            parent = fam_map.get(fam.parent_id) if fam.parent_id else None
            if parent is not None and int(parent.level or 2) == 1:
                category = parent.title
    if category is None and job_profile.parent_id:
        category = parent_titles.get(job_profile.parent_id)
    path = [part for part in (category, specialty) if part]
    return {
        "job_title": job_profile.title,
        "category_title": category,
        "specialty_title": specialty,
        "path": path,
    }


async def job_tree_fields_for_profiles(session, profiles: list[JobProfile | None]) -> dict[int, dict]:
    """批量给一批岗位画像补上树路径（给匹配记录列表复用，避免逐条查）。"""
    valid = [p for p in profiles if p is not None]
    if not valid:
        return {}
    fam_map = await _load_family_map(session)
    parent_ids = {int(p.parent_id) for p in valid if p.parent_id}
    parent_titles: dict[int, str | None] = {}
    if parent_ids:
        rows = (
            await session.execute(
                select(JobProfile.id, JobProfile.title).where(JobProfile.id.in_(parent_ids))
            )
        ).all()
        parent_titles = {int(pid): title for pid, title in rows}
    return {int(p.id): _tree_fields(p, fam_map, parent_titles) for p in valid}


def _candidate_scores(snapshot: ProfileSnapshot) -> dict[str, float]:
    """候选方六维分数：读快照冻结 JSON（**只保留有分的维度**）。

    ⚠️ 2026-10-25 十分制：缺证据的维度在库里是"没有这个键"（或 None），
    **不能当 0 分** —— 0 分会被 `compute_match_score` 算成 `min(0/job, 1)=0`，
    等于把"简历里没有证据"判成"能力为零"（评审 R4 的核心问题）。
    """
    raw = dict(getattr(snapshot, "six_dim_scores_json", None) or {})
    return {
        str(name): float(value)
        for name, value in raw.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    }


class ScaleMismatchError(RuntimeError):
    """两侧画像量程不一致（严格模式）→ 拒绝匹配并提示重建画像。

    为什么必须拦（评审 R2）：旧 1–5 画像迁移后是 1.5–9.5，新画像是 1–10，
    混算时 `min(user/job, 1.0)` 会把新旧差异当成能力差异，结论不可比。
    """

    def __init__(self, user_version: str | None, job_version: str | None):
        self.user_version = user_version
        self.job_version = job_version
        super().__init__(
            f"画像量程不一致：学生快照 rubric_version={user_version!r}、"
            f"岗位画像 rubric_version={job_version!r}；请重建画像后再匹配"
        )


def _snapshot_rubric_version(snapshot: ProfileSnapshot) -> str | None:
    version = getattr(snapshot, "rubric_version", None)
    return str(version) if version else None


def _job_rubric_version(job_profile) -> str | None:
    meta = getattr(job_profile, "portrait_meta", None)
    if isinstance(meta, dict):
        version = meta.get("rubric_version")
        if isinstance(version, str) and version.strip():
            return version.strip()
    return None


def _candidate_skills(snapshot: ProfileSnapshot) -> list[str]:
    """候选方**技能清单**：读快照冻结的五层画像（`hard_skills.tags`）。

    为什么读快照而不是实时查学生档案：匹配必须与"冻结那一刻的画像"一致，
    否则学生改完简历后历史匹配记录的分数无法复现（快照机制存在的理由）。
    """
    five_layers = getattr(snapshot, "five_layers_json", None) or {}
    hard = five_layers.get("hard_skills") if isinstance(five_layers, dict) else None
    tags = hard.get("tags") if isinstance(hard, dict) else None
    return [str(item) for item in (tags or [])]


async def _match_snapshot(
    snapshot: ProfileSnapshot,
    top_k: int,
    max_distance: float | None,
    session,
) -> list[dict[str, Any]]:
    results, _failures = await _match_snapshot_detailed(snapshot, top_k, max_distance, session)
    return results


# ── 匹配兜底（2026-10-24）──────────────────────────────────────────────────
#
# 为什么需要：主路径（向量召回 → 六维/技能打分）有四个会**静默返回 0 结果**的口子：
#   ①快照 embedding 是全零/空（生成时 embedding 服务失败）；②岗位向量表为空
#     （历史 bug：导入链路从不写岗位向量）；③`max_distance` 阈值比实际距离分布更严
#     （换 embedding provider 后距离整体上移就会全被过滤）；④打分全失败。
# 学生端看到"0 个匹配"却不知道为什么，也没法自救。
#
# 兜底分三级，**严格按顺序降级**，并把"用了哪一级"写进 `analysis.fallback`：
#   1. `relaxed_distance`：向量可用但被阈值卡光 → 同一条向量路、不设距离上限再取一次；
#   2. `rule_only`：向量不可用/仍空 → 只用**有六维画像或核心技能**的岗位算六维+技能分
#      （向量项记 0，分数上限因此更低，`analysis` 里写明）；
#   3. `catalog`：连有画像的岗位都没有 → 返回**最新入库**的岗位，明确标注"无匹配依据"。
#
# 三级都拿不到（岗位库为空）才返回空 —— 那本来也没什么可给的。

#: 兜底层级标识（写进 `analysis.fallback` 与接口响应）
FALLBACK_RELAXED_DISTANCE = "relaxed_distance"
FALLBACK_RULE_ONLY = "rule_only"
FALLBACK_CATALOG = "catalog"

#: 兜底时写入的"没有向量距离"哨兵值。`MatchResultItem.distance` 是必填 float，
#: 用它表示"这条结果不是向量召回的"，避免让前端/历史数据看到 null。
NO_VECTOR_DISTANCE = 1.0

#: `rule_only` 兜底最多扫多少个岗位（逐个查画像会 N+1，必须封顶）
RULE_ONLY_SCAN_LIMIT = 200

#: 判定"向量可用"所需的最小不同取值个数（2026-10-24）。
#: 真实 embedding 实测 distinct≈960；**常数占位向量**（全零 / 全 0.01）distinct=1。
#: 这里取 2 而不是更高的门槛：只拦"常数向量"这一种确定无意义的情况，
#: 避免把测试里的一热向量（distinct=2）之类误判成退化。
MIN_DISTINCT_VECTOR_VALUES = 2

_FALLBACK_NOTES: dict[str, str] = {
    FALLBACK_RELAXED_DISTANCE: "向量召回结果全部超出距离阈值，已放宽阈值重新匹配",
    FALLBACK_RULE_ONLY: (
        "画像向量不可用（或岗位向量缺失），本结果只按六维画像与核心技能计算，"
        "不含向量相似度，因此分数上限更低"
    ),
    FALLBACK_CATALOG: (
        "当前没有可用于匹配的岗位画像，以下是库中最新入库的岗位，仅供参考，不代表匹配结论"
    ),
}


def _has_usable_vector(snapshot: ProfileSnapshot) -> bool:
    """快照向量是否可用于召回。

    ⚠️ 不能用 `not vector`：pgvector 从库里读出来的是 **numpy 数组**，
    对多元素数组做真值判断会抛 `ValueError: truth value ... ambiguous`
    （2026-10-09 CI 实测）。显式判 None / 长度 / 是否全零。

    2026-10-24 补充（真实事故）：**常数占位向量**（如 `[0.01] * 1024`）不是全零，
    旧判定会放行 —— 于是拿它去搜，与所有岗位的距离都 ≈1.0，主路径必然 0 命中，
    兜底再把噪声当结果返回。真正的 embedding 一定有几百个不同取值（实测 distinct≈960），
    所以用"不同取值个数"做退化判定是安全且便宜的。
    """
    vector = snapshot.embedding
    if vector is None or len(vector) == 0:
        return False
    values = [float(v) for v in vector]
    if all(v == 0.0 for v in values):
        return False
    # 常数/近似常数（占位向量）→ 无检索意义
    return len(set(values)) >= MIN_DISTINCT_VECTOR_VALUES


def _dedupe_same_title(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一岗位（同名不同等级）只留**分数最高**的一条。

    为什么需要（2026-10-26 用户反馈「推荐岗位画像不能重复」）：
    `job_profiles` 是 **(岗位名, 等级)** 一行（Java/初级、Java/中级、Java/高级），
    匹配时同一个岗位会出现 2–3 次，学生端看到的就是"推荐重复"。
    调用方已按分数降序排好，所以"第一次出现"的就是最高分那条；
    其它等级的分数仍然在各自行里（管理端能查到），只是不在推荐列表里重复出现。
    """
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        title = item.pop("_title", None)
        key = str(title).strip().lower() if title else f"#{item.get('job_profile_id')}"
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _mark_fallback(
    results: list[dict[str, Any]], fallback: str
) -> list[dict[str, Any]]:
    """给兜底结果盖章：`analysis.fallback` + 一句人话说明（前端/管理端据此提示）。"""
    note = _FALLBACK_NOTES.get(fallback, "")
    for item in results:
        analysis = item.setdefault("analysis", {})
        analysis["fallback"] = fallback
        analysis["fallback_note"] = note
    return results


async def _load_weights_bulk(session, industries: set[str]) -> dict[str, dict[str, float]]:
    """一次 SQL 取回多个行业的维度权重（替代逐岗位 `get_dimension_weights` 的 N+1 查询）。

    查询失败时按行业返回 `{}`（调用方回落默认权重），与原逐行业查询的容错口径一致。
    """
    names = sorted({str(name or "").strip() or "技术研发岗" for name in industries})
    result: dict[str, dict[str, float]] = {name: {} for name in names}
    if not names:
        return result
    try:
        rows = (
            await session.execute(
                select(DimensionWeight).where(DimensionWeight.job_category.in_(names))
            )
        ).scalars().all()
    except Exception as exc:  # noqa: BLE001 - 权重读不到不该拖垮整轮匹配
        logger.warning("Failed to load dimension weights in bulk | error={}", exc)
        return result
    for row in rows:
        category = str(getattr(row, "job_category", "") or "")
        if category in result:
            result[category][row.top_dimension] = row.weight
    return result


async def _load_profiles_by_ids(session, job_profile_ids: list[int]) -> dict[int, JobProfile]:
    """一次 SQL 按 id 批量取岗位画像（替代逐条 `select(JobProfile).where(id==...)`）。"""
    ids = sorted({int(job_id) for job_id in job_profile_ids if job_id is not None})
    if not ids:
        return {}
    rows = (
        await session.execute(select(JobProfile).where(JobProfile.id.in_(ids)))
    ).scalars().all()
    return {int(row.id): row for row in rows}


async def _load_profile_titles(session, profile_ids: set[int]) -> dict[int, str | None]:
    """一次 SQL 批量取父岗位标题（替代循环里逐条查 parent）。"""
    ids = sorted({int(pid) for pid in profile_ids if pid is not None})
    if not ids:
        return {}
    rows = (
        await session.execute(
            select(JobProfile.id, JobProfile.title).where(JobProfile.id.in_(ids))
        )
    ).all()
    return {int(row[0]): row[1] for row in rows}


async def _score_hits(
    snapshot: ProfileSnapshot,
    hits: list[dict[str, Any]],
    session,
    top_k: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """对召回结果逐个打分（主路径与 `relaxed_distance` 兜底共用）。

    单岗位失败不影响整轮（B2-3）：失败行单独收集，落库记 `status='failed'`。
    """
    user_dims = _candidate_scores(snapshot)
    # B5：学生侧技能也读同一份冻结快照（`five_layers_json.hard_skills.tags`）
    user_skills = _candidate_skills(snapshot)
    skill_weight = float(get_settings().matching_skill_weight or 0.0)
    # 岗位二级树：一次把全量岗位族读进来，给每条命中补「大类 › 细分」路径
    fam_map = await _load_family_map(session)
    # 性能：原先每个命中岗位要查 3 次库（六维 + 岗位行 + 行业权重），N 条命中 = 3N 次往返；
    # 现在岗位行、维度权重、父岗位标题各一次批量查询，查询次数与命中数无关。
    profiles = await _load_profiles_by_ids(
        session, [hit["job_profile_id"] for hit in hits]
    )
    weights_by_industry = await _load_weights_bulk(
        session,
        {(profile.industry if profile else None) or "技术研发岗" for profile in profiles.values()},
    )
    parent_ids = {
        int(profile.parent_id)
        for profile in profiles.values()
        if profile is not None and isinstance(getattr(profile, "parent_id", None), int)
    }
    parent_titles: dict[int, str | None] = await _load_profile_titles(session, parent_ids)

    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for hit in hits:
        job_profile_id = hit["job_profile_id"]
        distance = hit["distance"]

        try:
            # 岗位行、六维画像（P5 起读 requirement_intensity）、核心技能（B5）
            # 全部来自上面批量预取的同一批行，循环里零数据库查询。
            job_profile = profiles.get(int(job_profile_id))
            job_dims = extract_job_dimensions(
                job_profile.requirement_intensity if job_profile is not None else None
            )

            # 量程一致性（2026-10-25 十分制，评审 R2）：两侧 rubric_version 必须相同，
            # 否则 1.5–9.5 的旧画像会和 1–10 的新画像混算，结论不可比。
            #
            # 判定口径：**只在岗位侧声明了版本时才比**。
            # - 岗位没画像（requirement_intensity 为空）→ 该维本来就会跳过，不存在混算；
            # - 岗位有画像但**没有版本标记**（历史/外部写入）→ 无法比较，
            #   只记 `scale_version_unknown` 让它可见，不拦整轮
            #   （否则一个缺元数据的岗位就能让所有用户匹配不了）。
            job_version = _job_rubric_version(job_profile)
            user_version = _snapshot_rubric_version(snapshot)
            scale_mismatch = job_version is not None and job_version != user_version
            if scale_mismatch and get_settings().matching_strict_scale:
                raise ScaleMismatchError(user_version, job_version)

            job_industry = (job_profile.industry if job_profile else None) or "技术研发岗"
            weights = weights_by_industry.get(job_industry) or {}
            if not weights:
                weights = {dim: 1.0 for dim in user_dims}

            # B5：显式技能命中率（`Java开发` 与 `Java` 都归约成 `Java`，所以能对上）
            skill_overlap = None
            if job_profile is not None:
                job_skills = extract_key_skills(job_profile)
                if job_skills or user_skills:
                    skill_overlap = match_skill_overlap(user_skills, job_skills)

            # Compute score
            score, analysis = compute_match_score(
                distance,
                user_dims,
                job_dims,
                weights,
                skill_overlap=skill_overlap,
                skill_weight=skill_weight,
            )
        except ScaleMismatchError:
            # 严格模式下这是**整轮拒绝**，不是"单岗位失败"，必须冒泡到调用方给出人话提示
            raise
        except Exception as exc:  # noqa: BLE001 - 行级容错，失败岗位单独报告
            logger.warning(
                "单岗位打分失败 | job_profile_id={} | error={}", job_profile_id, exc
            )
            failures.append(
                {"job_profile_id": job_profile_id, "error": f"{type(exc).__name__}: {exc}"[:200]}
            )
            continue

        if scale_mismatch:
            # 非严格模式：不拦，但必须让结论可识别（否则新旧混算的分数会被当真）
            analysis["scale_mismatch"] = True
        elif (
            job_profile is not None
            and job_profile.requirement_intensity
            and job_version is None
        ):
            # 有画像但没版本 → 无法比较，如实标注（不假装一致）
            analysis["scale_version_unknown"] = True

        results.append({
            "job_profile_id": job_profile_id,
            "match_score": score,
            "distance": distance,
            "analysis": analysis,
            **_tree_fields(job_profile, fam_map, parent_titles),
            # 去重用的临时键（同名不同等级只留最高分那条），返回前会被 pop 掉
            "_title": job_profile.title if job_profile is not None else None,
        })

    # Sort by score descending
    results.sort(key=lambda x: x["match_score"], reverse=True)
    results = _dedupe_same_title(results)

    return results[:top_k], failures


async def _match_snapshot_detailed(
    snapshot: ProfileSnapshot,
    top_k: int,
    max_distance: float | None,
    session,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """打分主流程，返回 `(成功结果, 单岗位失败列表)`。

    B2-3 起**单个岗位打分失败不再拖垮整轮**：原先循环里任何异常都会冒泡到
    `match_user_to_jobs` 的兜底 try → 整轮返回 `[]`（学生端看到"0 个匹配"却不知为何）。
    现在失败岗位单独收集，落库时记成 `status='failed'` 供管理端排查。
    """
    if not _has_usable_vector(snapshot):
        # R-5.6: 全零向量（embedding 降级）视为无命中；
        # null/零向量在已填充的 embedding 表上会排出 NaN，不如直接不查。
        # 兜底由 `match_user_to_jobs_with_fallback` 负责（`rule_only` / `catalog`）。
        return [], []

    # Step 1: Vector search against job embeddings (R-5.3: pass through top_k)
    hits = await search_jobs_by_vector(
        list(snapshot.embedding), top_k=top_k, max_distance=max_distance, session=session
    )
    if not hits:
        return [], []

    return await _score_hits(snapshot, hits, session, top_k)


async def match_user_to_jobs(
    user_id: int,
    snapshot: ProfileSnapshot,
    top_k: int = 10,
    max_distance: float = 0.5,
    session=None,
) -> list[dict[str, Any]]:
    """Read-only matching pipeline: search → score → rank.

    Args:
        user_id: User ID.
        snapshot: ProfileSnapshot with frozen embedding + six-dim scores.
        top_k: Number of top matches to return.
        max_distance: Maximum cosine distance threshold.
        session: Optional injected session.

    Returns:
        List of match results sorted by score (descending). No DB writes.
    """
    user_vector = snapshot.embedding
    # ⚠ 不能用 `not user_vector`：pgvector 从库里读出来的是 **numpy 数组**（装了 numpy 时），
    #    对多元素数组做真值判断会抛 ValueError: The truth value of an array with more than
    #    one element is ambiguous（2026-10-09 CI 实测：Ubuntu 上这条用例必挂，
    #    Windows 本地因为拿到的是 list 才没暴露）。显式判 None / 长度。
    if user_vector is None or len(user_vector) == 0 or all(v == 0.0 for v in user_vector):
        # R-5.6: all-zero vector (embedding fallback) is treated as no-match;
        # a null vector would otherwise rank NaN on the populated embedding table.
        return []

    own_session = session is None
    if own_session:
        session = async_session_factory()

    try:
        if own_session:
            async with session:
                return await _match_snapshot(snapshot, top_k, max_distance, session)
        return await _match_snapshot(snapshot, top_k, max_distance, session)
    except Exception as exc:
        logger.warning("Match pipeline failed | user_id={} | error={}", user_id, exc)
        return []


async def match_user_to_jobs_detailed(
    user_id: int,
    snapshot: ProfileSnapshot,
    top_k: int = 10,
    max_distance: float = 0.5,
    session=None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """同 `match_user_to_jobs`，但额外返回单岗位失败列表（B2-3 落明细用）。

    保留 `match_user_to_jobs` 的旧签名与返回值不变，避免影响既有调用点与测试。
    """
    user_vector = snapshot.embedding
    # 同 `match_user_to_jobs`：pgvector 可能给出 numpy 数组，真值判断会抛 ValueError
    if user_vector is None or len(user_vector) == 0 or all(v == 0.0 for v in user_vector):
        return [], []

    own_session = session is None
    if own_session:
        session = async_session_factory()

    try:
        if own_session:
            async with session:
                return await _match_snapshot_detailed(snapshot, top_k, max_distance, session)
        return await _match_snapshot_detailed(snapshot, top_k, max_distance, session)
    except Exception as exc:  # noqa: BLE001 - 整轮失败仍然兜底为「无结果」
        logger.warning("Match pipeline failed | user_id={} | error={}", user_id, exc)
        return [], []


# ── 兜底实现 ──────────────────────────────────────────────────────────────


async def _relaxed_distance_results(
    snapshot: ProfileSnapshot, top_k: int, session
) -> list[dict[str, Any]]:
    """**兜底 1**：向量可用但结果全被距离阈值卡掉 → 去掉阈值重取一次。

    只放宽距离，**不改打分公式**（同一套 `compute_match_score`），
    所以分数与主路径可比 —— 只是召回集更宽。
    """
    hits = await search_jobs_by_vector(
        list(snapshot.embedding), top_k=top_k, max_distance=None, session=session
    )
    if not hits:
        return []
    results, _failures = await _score_hits(snapshot, hits, session, top_k)
    return results


async def _rule_only_results(
    snapshot: ProfileSnapshot, top_k: int, session
) -> list[dict[str, Any]]:
    """**兜底 2**：完全不用向量，只按六维画像 + 核心技能算分。

    只考虑**真有依据**的岗位（有六维画像或核心技能）；连画像都没有的岗位留给兜底 3，
    避免这里用"没要求=满分"的退化逻辑把它们排到前面（那才是真正的误导）。

    分数口径：向量项按"最不相似"（distance=1.0 → similarity=0）参与同一个公式，
    所以分数上限是 0.6（+技能项），`analysis.fallback_note` 里已写明。
    """
    user_dims = _candidate_scores(snapshot)
    user_skills = _candidate_skills(snapshot)
    if not user_dims and not user_skills:
        return []

    skill_weight = float(get_settings().matching_skill_weight or 0.0)
    fam_map = await _load_family_map(session)
    jobs = (
        await session.execute(
            select(JobProfile)
            .where(JobProfile.node_type != "category")  # 大类汇总画像不参与匹配
            .order_by(JobProfile.id.asc())
            .limit(RULE_ONLY_SCAN_LIMIT)
        )
    ).scalars().all()
    # 一次查完全部行业权重：原先是每个岗位查 2 次库（六维 + 权重），N 个岗位 = 2N 次往返。
    weights_by_industry = await _load_weights_bulk(
        session, {(job.industry or "技术研发岗") for job in jobs}
    )

    results: list[dict[str, Any]] = []
    for job in jobs:
        # 六维直接读画像列（与 job_dimension_scores 同一套 extract_job_dimensions），不再查库
        job_dims = extract_job_dimensions(job.requirement_intensity)
        job_skills = extract_key_skills(job)
        if not job_dims and not job_skills:
            continue  # 没画像也没技能 → 这一层说不出任何话，交给 catalog 兜底

        weights = weights_by_industry.get(job.industry or "技术研发岗") or {}
        if not weights:
            weights = {dim: 1.0 for dim in user_dims}

        skill_overlap = (
            match_skill_overlap(user_skills, job_skills)
            if (job_skills or user_skills)
            else None
        )
        score, analysis = compute_match_score(
            NO_VECTOR_DISTANCE,
            user_dims,
            job_dims,
            weights,
            skill_overlap=skill_overlap,
            skill_weight=skill_weight,
        )
        results.append({
            "job_profile_id": job.id,
            "match_score": score,
            "distance": NO_VECTOR_DISTANCE,
            "analysis": analysis,
            **_tree_fields(job, fam_map),
            "_title": job.title,
        })

    results.sort(key=lambda item: item["match_score"], reverse=True)
    return _dedupe_same_title(results)[:top_k]


async def _catalog_results(top_k: int, session) -> list[dict[str, Any]]:
    """**兜底 3**：连有画像的岗位都没有 → 返回最新入库的岗位，**明确标注无依据**。"""
    fam_map = await _load_family_map(session)
    jobs = (
        await session.execute(
            select(JobProfile)
            .where(JobProfile.node_type != "category")
            .order_by(JobProfile.id.desc())
            .limit(top_k)
        )
    ).scalars().all()
    # 2026-10-26：同名不同等级只留最新一条（用户反馈"推荐岗位不能重复"）
    seen: set[str] = set()
    picked = []
    for job in jobs:
        key = str(job.title or "").strip().lower() or f"#{job.id}"
        if key in seen:
            continue
        seen.add(key)
        picked.append(job)
    return [
        {
            "job_profile_id": job.id,
            "match_score": 0.0,
            "distance": NO_VECTOR_DISTANCE,
            "analysis": {
                "vector_similarity": 0.0,
                "dimension_score": 0.0,
                "dimension_matches": {},
                "weights_used": {},
            },
            **_tree_fields(job, fam_map),
        }
        for job in picked
    ]


async def match_user_to_jobs_with_fallback(
    user_id: int,
    snapshot: ProfileSnapshot,
    top_k: int = 10,
    max_distance: float = 0.5,
    session=None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None]:
    """主路径 + **三级兜底**，返回 `(结果, 单岗位失败, 用了哪级兜底)`。

    兜底层级见模块注释（`FALLBACK_RELAXED_DISTANCE` / `FALLBACK_RULE_ONLY` /
    `FALLBACK_CATALOG`）。主路径正常命中时返回的第三项是 ``None``。

    ⚠️ 只 **`run_matching`** 走这个入口（要落明细的那条链）；`match_user_to_jobs`
    / `match_user_to_jobs_detailed` 的旧行为**保持不变**（单测直接打它们）。
    """
    results, failures = await match_user_to_jobs_detailed(
        user_id=user_id,
        snapshot=snapshot,
        top_k=top_k,
        max_distance=max_distance,
        session=session,
    )
    if results:
        return results, failures, None

    own_session = session is None
    if own_session:
        session = async_session_factory()

    try:
        if own_session:
            async with session:
                return await _run_fallbacks(snapshot, top_k, failures, session)
        return await _run_fallbacks(snapshot, top_k, failures, session)
    except Exception as exc:  # noqa: BLE001 - 兜底本身失败也不能让接口 500
        logger.warning("匹配兜底失败 | user_id={} | error={}", user_id, exc)
        return [], failures, None
    finally:
        if own_session:
            pass  # async with 已负责关闭


async def _run_fallbacks(
    snapshot: ProfileSnapshot,
    top_k: int,
    failures: list[dict[str, Any]],
    session,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None]:
    """按 1 → 2 → 3 顺序降级，命中即返回。"""
    if _has_usable_vector(snapshot):
        relaxed = await _relaxed_distance_results(snapshot, top_k, session)
        if relaxed:
            logger.info(
                "匹配兜底生效 | level={} | results={}", FALLBACK_RELAXED_DISTANCE, len(relaxed)
            )
            return _mark_fallback(relaxed, FALLBACK_RELAXED_DISTANCE), failures, (
                FALLBACK_RELAXED_DISTANCE
            )

    rule_only = await _rule_only_results(snapshot, top_k, session)
    if rule_only:
        logger.info(
            "匹配兜底生效 | level={} | results={}", FALLBACK_RULE_ONLY, len(rule_only)
        )
        return _mark_fallback(rule_only, FALLBACK_RULE_ONLY), failures, FALLBACK_RULE_ONLY

    catalog = await _catalog_results(top_k, session)
    if catalog:
        logger.info("匹配兜底生效 | level={} | results={}", FALLBACK_CATALOG, len(catalog))
        return _mark_fallback(catalog, FALLBACK_CATALOG), failures, FALLBACK_CATALOG

    return [], failures, None
