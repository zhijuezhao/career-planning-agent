"""管理端行业字典与岗位族 API（F1）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.admin.auth import require_admin
from app.domain.models.user import User
from app.domain.services import collect_service, job_industry_service
from app.infrastructure.database import get_db
from app.schemas.collect import (
    BulkApproveRequest,
    FamilyCreate,
    FamilyListResponse,
    FamilyResponse,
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


@router.get("/families", response_model=FamilyListResponse)
async def list_families(
    industry_code: str | None = None,
    status_filter: str | None = Query(None, alias="status"),
    include_inactive: bool = False,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = await job_industry_service.list_families(
        db,
        industry_code=industry_code,
        status=status_filter,
        include_inactive=include_inactive,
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


@router.post("/staging/approve", response_model=StagingApproveResponse)
async def approve_staging(
    data: StagingApproveRequest,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    stats = await collect_service.approve_staging(db, data.ids)
    await db.commit()
    return StagingApproveResponse(**stats)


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
