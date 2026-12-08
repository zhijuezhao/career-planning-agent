from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1._params import IDPath
from app.api.v1.auth import require_auth
from app.api.v1.snapshot_task import start_snapshot_task
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.models.student_profile import StudentProfile
from app.domain.models.user import User
from app.domain.services.portrait_gate import DECLARED_ABSENT_KEY, evaluate
from app.domain.services.snapshot_service import create_profile_snapshot
from app.domain.services.snapshot_task_service import create_task, get_task
from app.infrastructure.database import async_session_factory, get_db
from app.schemas.profile import (
    ProfileResponse,
    ProfileUpdate,
    SnapshotCreateResponse,
    SnapshotDetailResponse,
    SnapshotPollResponse,
    SnapshotSummary,
)

router = APIRouter()
logger = logging.getLogger(__name__)


# ── resume_form 存取（纯存储，前端组装展开结构）───────────────────────────────


@router.get("/profile", response_model=ProfileResponse)
async def get_profile(
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> ProfileResponse:
    profile = (
        await db.execute(
            select(StudentProfile).where(StudentProfile.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    return ProfileResponse(resume_form=profile.resume_form if profile else {})


@router.put("/profile", response_model=ProfileResponse)
async def put_profile(
    body: ProfileUpdate,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> ProfileResponse:
    profile = (
        await db.execute(
            select(StudentProfile).where(StudentProfile.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if profile is None:
        profile = StudentProfile(user_id=current_user.id)
        db.add(profile)
    form = dict(body.resume_form or {})
    # 「暂时没有」是补评接口写入的声明，不属于前端回填表单。
    # PUT 是整表覆盖：如果调用方没带这个键，必须保留既有声明，否则确认回填会把
    # declared_absent 冲掉 → 快照闸门再次报缺维（2026-11-21 用户实测复现）。
    if DECLARED_ABSENT_KEY not in form and isinstance(profile.resume_form, dict):
        existing_absent = profile.resume_form.get(DECLARED_ABSENT_KEY)
        if existing_absent:
            form[DECLARED_ABSENT_KEY] = existing_absent
    profile.resume_form = form
    await db.commit()
    await db.refresh(profile)
    return ProfileResponse(resume_form=profile.resume_form)


# ── 快照：异步创建 + 轮询 + 列表 + 详情 ──────────────────────────────────────


async def _run_snapshot_bg(user_id: int, sleep: float = 0.5) -> object:
    """后台任务：等待请求 session 释放后再开独立 session 建快照。"""
    await asyncio.sleep(sleep)
    async with async_session_factory() as session:
        return await create_profile_snapshot(user_id, session)


@router.post("/profile/snapshot", response_model=SnapshotCreateResponse)
async def create_snapshot(
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> SnapshotCreateResponse:
    """创建画像快照（异步任务）——**六维不完整会在这里被拒绝**（Step 13）。

    为什么闸门放在这里而不是 `PUT /profile`：
    - 表单是**草稿**（用户可能只填一半就去干别的），拦它会让用户白填；
    - 快照是"入库"的那份永冻数据，匹配只读它 —— 拦在这里才是真闸门；
    - 快照是异步任务，校验必须在**起任务之前**同步做完，否则只能异步失败（转圈后报错）。
    """
    profile = (
        await db.execute(
            select(StudentProfile).where(StudentProfile.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    form = dict(profile.resume_form or {}) if profile else {}

    status = evaluate(form)
    if not status.complete:
        message = (
            "简历还没有解析出可用的能力信息（可能没有文本层，比如扫描件），"
            "请换一份可复制文字的 PDF 重新上传"
            if status.blank
            else f"画像还缺 {len(status.missing)} 个维度：{'、'.join(status.missing)}"
        )
        raise HTTPException(
            status_code=422,
            detail={
                "code": "PORTRAIT_INCOMPLETE",
                "message": message,
                "blank": status.blank,
                "missing": status.missing,
                "scored": status.scored,
                "declared_absent": status.declared_absent,
            },
        )

    # 任务先落库再起后台：多 worker 下 POST 与轮询可能落在不同进程，
    # 只有 DB 里的行能让另一个 worker 回答"到哪一步了"（审计 A / P42）。
    task = await create_task(db, current_user.id)
    start_snapshot_task(task.task_id, lambda: _run_snapshot_bg(current_user.id))
    return SnapshotCreateResponse(task_id=task.task_id)


@router.get("/profile/snapshot/{task_id}", response_model=SnapshotPollResponse)
async def poll_snapshot(
    task_id: str,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> SnapshotPollResponse:
    # 限定 user_id：任务 id 虽然是 uuid，但不该让别人探到"你画像生成完了没"
    task = await get_task(db, task_id, current_user.id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.status == "failed":
        return SnapshotPollResponse(status="failed", message=task.message)
    if task.status == "done":
        return SnapshotPollResponse(status="done", snapshot_id=task.snapshot_id)
    return SnapshotPollResponse(status="running")


@router.get("/profile/snapshots", response_model=list[SnapshotSummary])
async def list_snapshots(
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> list[SnapshotSummary]:
    rows = (
        await db.execute(
            select(ProfileSnapshot)
            .where(ProfileSnapshot.user_id == current_user.id)
            .order_by(ProfileSnapshot.created_at.desc())
        )
    ).scalars().all()
    return [
        SnapshotSummary(
            id=s.id,
            serial_no=s.serial_no,
            description=s.description,
            created_at=s.created_at,
        )
        for s in rows
    ]


@router.get("/profile/snapshots/{sid}", response_model=SnapshotDetailResponse)
async def snapshot_detail(
    sid: IDPath,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
) -> SnapshotDetailResponse:
    snap = (
        await db.execute(
            select(ProfileSnapshot).where(
                ProfileSnapshot.id == sid,
                ProfileSnapshot.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if snap is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return SnapshotDetailResponse(
        id=snap.id,
        serial_no=snap.serial_no,
        description=snap.description,
        created_at=snap.created_at,
        form=snap.form_raw_json,
        five_layers=snap.five_layers_json,
        dimension_scores=snap.six_dim_scores_json,
        evidence_pool=snap.evidence_pool_json or [],
        # 不能用 `bool(snap.embedding)`：pgvector 给出的是 numpy 数组，
        # 多元素数组真值判断会抛 ValueError（2026-10-09 CI 实测）
        has_embedding=snap.embedding is not None and len(snap.embedding) > 0,
    )
