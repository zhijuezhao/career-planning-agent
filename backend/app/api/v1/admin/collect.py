"""管理端行业字典与岗位族 API（F1）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.admin.auth import require_admin
from app.domain.models.user import User
from app.domain.services import job_industry_service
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


__all__ = ["router"]
