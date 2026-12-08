from __future__ import annotations

import logging
import re
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dimensions.rubrics import RUBRIC_VERSION
from app.core.llm.embeddings import get_embeddings
from app.core.resume_agent.embedding_text import build_portrait_text
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.models.student_profile import StudentProfile

logger = logging.getLogger(__name__)

#: `p1/p2/...` 的自然序（`p2` 必须排在 `p10` 前），用于证据池稳定化
_POOL_ID_RE = re.compile(r"^p(\d+)$")


def _stable_evidence_pool(form_raw: dict) -> list[dict]:
    """把表单里的证据池按 id **稳定排序**（同内容每次序列化完全一致）。

    为什么必须：快照去重比较 `form_raw_json == 当前 form`。证据池若顺序抖动，
    同一份画像每次点"生成"都会"看起来变了"→ 重复建快照。
    """
    raw = form_raw.get("evidence_pool")
    if not isinstance(raw, list):
        return []
    items = [item for item in raw if isinstance(item, dict)]

    def key(item: dict) -> tuple[int, int, str]:
        value = str(item.get("id") or "")
        match = _POOL_ID_RE.match(value)
        if match:
            return (0, int(match.group(1)), "")
        return (1, 0, value)

    return sorted(items, key=key)


# Vector(1024) NOT NULL 且无 server default：pgvector 拒绝 0 维向量，
# embedding 不可用时一律用零向量占位（快照创建绝不因 embedding 失败）。
_ZERO_EMBEDDING = [0.0] * 1024


def _six_dim_scores(form_raw: dict) -> dict:
    """把表单里的六维评分归一为 **扁平** {维度名: 分数} 映射。

    匹配服务 `_candidate_scores()` 直接读 `ProfileSnapshot.six_dim_scores_json`
    并以其 key 作为维度名，因此这里必须存扁平映射：
    - 优先 form["six_dim_scores"]（前端显式提供的扁平映射）
    - 否则从 form["dimension_scoring"]["dimensions"][dim]["score"] 抽取
    若整份 DimensionScoring 原样入库，`job_matcher.compute_match_score` 会把
    total_dim_score / profile_type / dimensions 当成维度名，导致六维对比全部错位（R-11.7）。
    """
    flat = form_raw.get("six_dim_scores")
    if isinstance(flat, dict) and flat:
        out: dict[str, float] = {}
        for name, value in flat.items():
            if isinstance(value, (int, float)):
                out[str(name)] = float(value)
        if out:
            return out

    scoring = form_raw.get("dimension_scoring") or {}
    dimensions = scoring.get("dimensions") if isinstance(scoring, dict) else None
    if isinstance(dimensions, dict):
        out = {}
        for name, detail in dimensions.items():
            if isinstance(detail, dict) and isinstance(detail.get("score"), (int, float)):
                out[str(name)] = float(detail["score"])
        if out:
            return out

    return {}


async def create_profile_snapshot(user_id: int, db: AsyncSession) -> ProfileSnapshot:
    """为 user 创建（或去重回用）ProfileSnapshot，返回已提交实例。

    R-3/4-2: 先确保 student_profiles 行存在（profile_id 非空 FK 依赖）。
    R-4-3: 快照 = 纯冻结——five_layers 取 form["five_layers"]，
           六维分数取 form["dimension_scoring"]（Task 3 解析-only 不落候选行）。
    R-4-1: embedding 调用受保护；任何异常或空文本 → 零向量占位。
    """
    form_row = (
        await db.execute(
            select(StudentProfile).where(StudentProfile.user_id == user_id)
        )
    ).scalar_one_or_none()

    if form_row is None:
        form_row = StudentProfile(user_id=user_id)
        db.add(form_row)
        await db.flush()

    form_raw = dict(form_row.resume_form) if form_row.resume_form else {}
    # 证据池稳定化：只规范顺序，不增删条目；表单里没有该键就不补（保持旧表单形状）
    evidence_pool = _stable_evidence_pool(form_raw)
    if "evidence_pool" in form_raw:
        form_raw["evidence_pool"] = evidence_pool

    # 去重：user 最新快照的 form_raw_json == 当前 form → 直接返回既有（不变更）
    existing = (
        await db.execute(
            select(ProfileSnapshot)
            .where(ProfileSnapshot.user_id == user_id)
            .order_by(ProfileSnapshot.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None and existing.form_raw_json == form_raw:
        return existing

    # 组装（所有数据来自 form_raw —— 上传返回的 five_layers/dimension_scoring 已随表单回填）
    five_layers = form_raw.get("five_layers") or {}
    dims = _six_dim_scores(form_raw)

    text = build_portrait_text(five_layers)
    if text.strip():
        try:
            vec = await get_embeddings().aembed_query(text)
            # 不能写 `if not vec`：embedding 可能是 numpy 数组，多元素数组真值判断会抛
            # ValueError（2026-10-09 CI 实测；pgvector/langchain 版本不同会给出 list 或 ndarray）
            if vec is None or len(vec) == 0:
                vec = _ZERO_EMBEDDING
        except Exception:  # embedding 服务故障 → 零向量，绝不 fail 快照
            logger.exception("embedding failed, using zero vector | user_id=%s", user_id)
            vec = _ZERO_EMBEDDING
    else:
        vec = _ZERO_EMBEDDING

    snap = ProfileSnapshot(
        user_id=user_id,
        profile_id=user_id,  # profile_id=user_id（1:1，见 Interfaces 注）
        form_raw_json=form_raw,
        five_layers_json=five_layers,
        six_dim_scores_json=dims,
        # 证据池随快照冻结；single 模式/旧表单没有证据 → NULL（读取侧按 []）
        evidence_pool_json=evidence_pool or None,
        embedding=vec,
        serial_no=uuid.uuid4(),
        description="",
        matched_at=None,
        # 2026-10-25 十分制：优先用表单里带回来的版本（解析时写入），
        # 否则落当前版本 —— 匹配端严格模式据此判断"能不能和岗位画像混算"。
        rubric_version=form_raw.get("rubric_version") or RUBRIC_VERSION,
    )
    db.add(snap)
    await db.commit()
    await db.refresh(snap)
    return snap


async def get_latest_snapshot(db: AsyncSession, user_id: int) -> ProfileSnapshot | None:
    """该用户**最近一次**能力快照（没有则 None）。

    同秒创建时用 `id` 兜底排序，保证"最新"是确定的。
    抽成一处是因为 P4 的 `user_snapshot` 工具与 P5 的 `gap_analysis` 都要它 ——
    重复实现迟早会在"按什么排序算最新"上分叉。
    """
    return (
        await db.execute(
            select(ProfileSnapshot)
            .where(ProfileSnapshot.user_id == user_id)
            .order_by(ProfileSnapshot.created_at.desc(), ProfileSnapshot.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
