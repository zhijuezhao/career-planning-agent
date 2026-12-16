from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1._params import IDPath
from app.api.v1.auth import require_auth
from app.core.matching.job_matcher import job_tree_fields_for_profiles
from app.domain.models.job import JobProfile
from app.domain.models.match_record import JobMatchRecord
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.models.user import User
from app.domain.services.matching_service import run_matching
from app.infrastructure.database import get_db
from app.schemas.matching import (
    MatchRecordItem,
    MatchRecordListResponse,
    MatchRunRequest,
    MatchRunResponse,
)

router = APIRouter()


@router.post("/run", response_model=MatchRunResponse)
async def run_match(
    body: MatchRunRequest,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    """执行人岗匹配（读快照 embedding + 冻结六维分数），并把明细落库（B2-3）。

    落库与 `matched_at` 在**同一事务**提交：要么"这轮匹配 + 明细"一起成功，
    要么都不留痕；同一快照重复匹配会覆盖上一轮明细（见 `match_record_service`）。
    """
    snap = (
        await db.execute(
            select(ProfileSnapshot).where(
                ProfileSnapshot.id == body.profile_snapshot_id,
                ProfileSnapshot.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if not snap:
        raise HTTPException(status_code=404, detail="快照不存在")

    outcome = await run_matching(current_user.id, snap, body.top_k, body.max_distance, db)

    if outcome.scale_mismatch:
        # 严格模式：两侧画像量程不一致 → **不落 matched_at、不落明细**，
        # 直接告诉用户重建画像（2026-10-25 十分制）。
        logger.warning(
            "匹配被拒绝（量程不一致）| user_id={} | snapshot_id={}",
            current_user.id,
            snap.id,
        )
        return MatchRunResponse(
            user_id=current_user.id,
            profile_snapshot_id=snap.id,
            total=0,
            results=[],
            fallback=None,
            scale_mismatch=True,
            message=outcome.message,
        )

    # 决策 #2：落 matched_at = now() 作为「匹配完成」标记（即使结果为 0 项也写）
    snap.matched_at = func.now()
    await db.commit()

    logger.info(
        "匹配完成 | user_id={} | snapshot_id={} | hits={} | failed={} | duration_ms={} | fallback={}",
        current_user.id,
        snap.id,
        outcome.records_saved,
        outcome.records_failed,
        outcome.duration_ms,
        outcome.fallback or "-",
    )

    return MatchRunResponse(
        user_id=current_user.id,
        profile_snapshot_id=snap.id,
        total=len(outcome.items),
        results=outcome.items[:3],
        # 降级标记透传给前端（None = 主路径正常命中）；兜底明细本身也已落库
        fallback=outcome.fallback,
    )


@router.get("/snapshots/{snapshot_id}/records", response_model=MatchRecordListResponse)
async def list_match_records(
    snapshot_id: IDPath,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    """读取某个快照**最近一次**匹配的落库明细（只读，零 LLM 成本）。

    同一快照重复匹配会覆盖上一轮明细（`match_record_service.save_match_run`），
    所以这里始终返回"最近一次运行"的结果，按 rank 升序。
    快照必须属于当前用户，否则 404（不区分"不存在"与"别人的"）。
    """
    snap = (
        await db.execute(
            select(ProfileSnapshot).where(
                ProfileSnapshot.id == snapshot_id,
                ProfileSnapshot.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if snap is None:
        raise HTTPException(status_code=404, detail="快照不存在")

    rows = (
        await db.execute(
            select(JobMatchRecord, JobProfile)
            .join(JobProfile, JobProfile.id == JobMatchRecord.job_profile_id)
            .where(JobMatchRecord.profile_snapshot_id == snapshot_id)
            .order_by(JobMatchRecord.rank.asc(), JobMatchRecord.id.asc())
        )
    ).all()

    # 岗位二级树：给每条匹配记录补「大类 › 细分」路径
    tree_fields = await job_tree_fields_for_profiles(db, [job for _record, job in rows])

    items = [
        MatchRecordItem(
            job_profile_id=record.job_profile_id,
            job_title=job.title,
            score=record.score,
            rank=record.rank,
            status=record.status,
            analysis=record.analysis,
            rubric_version=record.rubric_version,
            matched_at=record.matched_at,
            category_title=tree_fields.get(job.id, {}).get("category_title"),
            specialty_title=tree_fields.get(job.id, {}).get("specialty_title"),
            path=list(tree_fields.get(job.id, {}).get("path") or []),
        )
        for record, job in rows
    ]
    return MatchRecordListResponse(
        profile_snapshot_id=snapshot_id,
        total=len(items),
        items=items,
    )
