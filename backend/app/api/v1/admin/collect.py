"""管理端行业字典与岗位族 API（F1）。"""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException, Query, status
from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.admin.auth import require_admin
from app.core.job_agent.collect.browser.login import read_login_state, request_host_login
from app.domain.models.user import User
from app.domain.services import (
    collect_service,
    job_category_service,
    job_industry_service,
    job_tree_service,
    review_jobs,
)
from app.domain.services.job_tree_service import FamilyClassifyError
from app.infrastructure.database import get_db
from app.schemas.collect import (
    AutoClassifyRequest,
    AutoClassifyResponse,
    BulkApproveRequest,
    CategoryRollupRequest,
    CategoryRollupResponse,
    ClassifyAllRequest,
    ClassifyAllResponse,
    FamilyCreate,
    FamilyListResponse,
    FamilyResponse,
    FamilyTreeResponse,
    FamilyUpdate,
    GenerateFamiliesRequest,
    IndustryCreate,
    IndustryListResponse,
    IndustryResponse,
    IndustryUpdate,
)
from app.schemas.collect_staging import (
    StagingApproveRequest,
    StagingApproveResponse,
    StagingDetailResponse,
    StagingListResponse,
    StagingRejectRequest,
    StagingResponse,
)

router = APIRouter()


@router.get("/industries", response_model=IndustryListResponse)
async def list_industries(
    include_inactive: bool = False,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = await job_industry_service.list_industries(db, include_inactive=include_inactive)
    return IndustryListResponse(
        total=len(rows), items=[IndustryResponse.model_validate(row) for row in rows]
    )


@router.post("/industries", response_model=IndustryResponse, status_code=status.HTTP_201_CREATED)
async def create_industry(
    data: IndustryCreate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        row = await job_industry_service.create_industry(
            db,
            code=data.code,
            name=data.name,
            aliases=data.aliases,
            level=data.level,
            parent_code=data.parent_code,
        )
        await db.commit()
        await db.refresh(row)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return IndustryResponse.model_validate(row)


@router.patch("/industries/{code}", response_model=IndustryResponse)
async def update_industry(
    code: str,
    data: IndustryUpdate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        row = await job_industry_service.update_industry(
            db, code, **data.model_dump(exclude_unset=True)
        )
        await db.commit()
        await db.refresh(row)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return IndustryResponse.model_validate(row)


@router.delete("/industries/{code}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_industry(
    code: str,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        await job_industry_service.delete_industry(db, code)
        await db.commit()
    except job_industry_service.IndustryInUseError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/families/tree", response_model=FamilyTreeResponse)
async def get_family_tree(
    industry_code: str = Query(..., max_length=64),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """岗位树（大类 › 细分）。未挂到大类的存量岗位族归到虚拟「未归类」节点。"""
    data = await job_tree_service.family_tree(db, industry_code)
    return FamilyTreeResponse(**data)


@router.post("/families/auto-classify", response_model=AutoClassifyResponse)
async def auto_classify_families(
    data: AutoClassifyRequest,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """让模型把「未归类」的细分岗位族归到（新建或已有的）大类下。"""
    try:
        result = await job_tree_service.auto_classify(db, data.industry_code)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FamilyClassifyError as exc:
        await db.rollback()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return AutoClassifyResponse(**result)


@router.post("/families/classify-all", response_model=ClassifyAllResponse)
async def classify_all_families(
    data: ClassifyAllRequest,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """一键处理：逐个行业 AI 归类（有未归类的），再统一重算大类汇总画像。"""
    try:
        result = await job_tree_service.classify_and_rollup_all(
            db, industry_codes=data.industry_codes or None
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return ClassifyAllResponse(**result)


@router.post("/families/rollup", response_model=CategoryRollupResponse)
async def rollup_category_profiles(
    data: CategoryRollupRequest,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """重算大类汇总画像（由子细分画像确定性汇总；顺带回填存量画像的细分族归属）。"""
    try:
        stats = await job_category_service.rollup_categories(
            db, industry_code=data.industry_code or None
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return CategoryRollupResponse(**stats)


@router.get("/families", response_model=FamilyListResponse)
async def list_families(
    industry_code: str | None = None,
    status_filter: str | None = Query(None, alias="status"),
    level: int | None = Query(None, ge=1, le=2, description="1=大类，2=细分"),
    include_inactive: bool = False,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = await job_industry_service.list_families(
        db,
        industry_code=industry_code,
        status=status_filter,
        include_inactive=include_inactive,
        level=level,
    )
    return FamilyListResponse(
        total=len(rows), items=[FamilyResponse.model_validate(row) for row in rows]
    )


@router.post("/families", response_model=FamilyResponse, status_code=status.HTTP_201_CREATED)
async def create_family(
    data: FamilyCreate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        row = await job_industry_service.create_family(db, **data.model_dump())
        await db.commit()
        await db.refresh(row)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FamilyResponse.model_validate(row)


@router.patch("/families/{family_id}", response_model=FamilyResponse)
async def update_family(
    family_id: int,
    data: FamilyUpdate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        row = await job_industry_service.update_family(
            db, family_id, **data.model_dump(exclude_unset=True)
        )
        await db.commit()
        await db.refresh(row)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FamilyResponse.model_validate(row)


@router.delete("/families/{family_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_family(
    family_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        await job_industry_service.delete_family(db, family_id)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/families/generate", response_model=FamilyListResponse)
async def generate_families(
    data: GenerateFamiliesRequest,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        rows = await job_industry_service.generate_families(
            db, industry_code=data.industry_code, limit=data.limit
        )
        await db.commit()
        for row in rows:
            await db.refresh(row)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FamilyListResponse(
        total=len(rows), items=[FamilyResponse.model_validate(row) for row in rows]
    )


@router.post("/families/bulk-approve", response_model=FamilyListResponse)
async def bulk_approve_families(
    data: BulkApproveRequest,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await job_industry_service.bulk_approve(db, data.family_ids)
    await db.commit()
    rows = await job_industry_service.list_families(db, include_inactive=True)
    approved = [row for row in rows if row.id in set(data.family_ids)]
    return FamilyListResponse(
        total=len(approved), items=[FamilyResponse.model_validate(row) for row in approved]
    )


@router.get("/staging", response_model=StagingListResponse)
async def list_staging(
    task_id: int | None = None,
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = await collect_service.list_staging(
        db, task_id=task_id, status=status_filter, limit=limit
    )
    counts = await collect_service.staging_counts(db, task_id) if task_id else {}
    return StagingListResponse(
        total=len(rows),
        counts=counts,
        items=[StagingResponse.model_validate(row) for row in rows],
    )


@router.get("/browser/login")
async def boss_login_status(
    current_user: User = Depends(require_admin),
):
    """BOSS 登录态：Cookie 文件是否有效 + 登录窗口状态 + 宿主机登录桥是否在线。"""
    state = await asyncio.to_thread(read_login_state)
    return {**state.as_dict(), "hint": state.hint()}


@router.post("/browser/login")
async def boss_login_start(
    current_user: User = Depends(require_admin),
):
    """让宿主机把 BOSS 登录窗口弹出来（容器弹不出可见窗口，只能由宿主机进程做）。"""
    result = await asyncio.to_thread(request_host_login)
    if not result.get("ok"):
        raise HTTPException(
            status_code=503,
            detail=result.get("hint") or result.get("reason") or "宿主机登录桥不可用",
        )
    return {**result, "hint": "登录窗口已弹出，在弹出的 Chrome 里完成登录即可，这里会自动变成已登录"}


@router.get("/staging/pending")
async def pending_review(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """待审队列（按 staged 行统计）：管理端顶部提示条与「去看待审」都用它。"""
    return await collect_service.pending_review(db)


@router.get("/staging/{staging_id}", response_model=StagingDetailResponse)
async def get_staging_detail(
    staging_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """审核看板用：单条样本的岗位全文（列表里不带长文本）。"""
    row = await collect_service.get_staging(db, staging_id)
    if row is None:
        raise HTTPException(status_code=404, detail="样本不存在")
    return StagingDetailResponse.model_validate(row)


@router.post("/staging/approve", response_model=None)
async def approve_staging(
    data: StagingApproveRequest,
    background: bool = Query(
        True,
        description="默认后台跑并返回 job_id；传 false 则同步跑完再返回（脚本/排错用）",
    ),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """把待审样本送回导入管线。

    为什么要后台跑：一批 20 多条实测要 290~350 秒（LLM 抽取 + 向量化 + 聚合）。
    同步返回会让浏览器 30 秒超时、用户重复点击、同一批数据被并发跑好几遍
    （2026-12-15 真机事故）。所以默认立刻返回 `job_id`，前端轮询进度。
    """
    if not background:
        started = time.monotonic()
        stats = await collect_service.approve_staging(db, data.ids, manual=data.manual)
        await db.commit()
        followup_id = stats.get("followup_task_id")
        if followup_id:
            # 缺口补采任务已随审批一起提交：提交之后再启动它跑
            from app.domain.services import agent_task_service

            agent_task_service.schedule_task_run(int(followup_id))
        logger.info(
            "审批入库完成（同步）| ids={} | accepted={} | 耗时={:.1f}s",
            len(data.ids),
            stats.get("accepted"),
            time.monotonic() - started,
        )
        return {"queued": False, **StagingApproveResponse(**stats).model_dump(),
                "followup_task_id": followup_id}

    job, started_now = review_jobs.start_or_current(data.ids, manual=data.manual)
    logger.info(
        "审批入库作业{} | job={} | ids={}",
        "已启动" if started_now else "复用进行中的",
        job.id,
        len(data.ids),
    )
    return {
        "queued": True,
        "started": started_now,
        "job_id": job.id,
        "state": job.state,
        "total": job.total,
        "message": (
            f"已开始入库 {job.total} 条（通常 1~6 分钟）"
            if started_now
            else f"上一批还在入库（{job.accepted}/{job.total}），这次不重复提交"
        ),
    }


@router.get("/staging/approve/jobs/{job_id}", response_model=None)
async def approve_job_status(
    job_id: str,
    current_user: User = Depends(require_admin),
) -> dict:
    """查入库作业进度（前端每 2 秒轮询一次）。"""
    job = review_jobs.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="作业不存在（服务重启会清空）")
    return job.as_dict()


@router.post("/staging/reject", response_model=StagingApproveResponse)
async def reject_staging(
    data: StagingRejectRequest,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rejected = await collect_service.reject_staging(db, data.ids, reason=data.reason)
    await db.commit()
    return StagingApproveResponse(accepted=0, rejected=rejected, skipped=0)


__all__ = ["router"]
