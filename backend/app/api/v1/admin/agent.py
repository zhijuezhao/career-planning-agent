"""管理端 Agent 任务 API（F0）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.admin.auth import require_admin
from app.domain.models.user import User
from app.domain.services import agent_task_service
from app.infrastructure.database import get_db
from app.schemas.agent_task import (
    AgentTaskCreate,
    AgentTaskDetail,
    AgentTaskListResponse,
    AgentTaskResponse,
    AgentTaskStepResponse,
)

router = APIRouter()


@router.post("", response_model=AgentTaskDetail, status_code=status.HTTP_201_CREATED)
async def create_task(
    data: AgentTaskCreate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        task = await agent_task_service.create_task(
            db,
            task_type=data.task_type,
            task_key=data.task_key,
            industry_code=data.industry_code,
            adapter=data.adapter,
            input_data=data.input,
            created_by=current_user.id,
        )
        await db.commit()
        await db.refresh(task)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="task_key 已存在或 industry_code 无效") from exc
    return AgentTaskDetail.model_validate(task)


@router.get("", response_model=AgentTaskListResponse)
async def list_tasks(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    status_filter: str | None = Query(None, alias="status"),
    task_type: str | None = Query(None),
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    items, total = await agent_task_service.list_tasks(
        db, skip=skip, limit=limit, status=status_filter, task_type=task_type
    )
    return AgentTaskListResponse(
        total=total,
        items=[AgentTaskResponse.model_validate(item) for item in items],
    )


@router.get("/{task_id}", response_model=AgentTaskDetail)
async def get_task(
    task_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    task = await agent_task_service.get_task(db, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    steps = await agent_task_service.get_steps(db, task_id)
    detail = AgentTaskDetail.model_validate(task)
    detail.steps = [AgentTaskStepResponse.model_validate(step) for step in steps]
    return detail


@router.post("/{task_id}/start", response_model=AgentTaskResponse, status_code=status.HTTP_202_ACCEPTED)
async def start_task(
    task_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        task = await agent_task_service.start_task(db, task_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return AgentTaskResponse.model_validate(task)


@router.post("/{task_id}/retry", response_model=AgentTaskResponse, status_code=status.HTTP_202_ACCEPTED)
async def retry_task(
    task_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        task = await agent_task_service.start_task(db, task_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return AgentTaskResponse.model_validate(task)


@router.post("/{task_id}/cancel", response_model=AgentTaskResponse)
async def cancel_task(
    task_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        task = await agent_task_service.cancel_task(db, task_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return AgentTaskResponse.model_validate(task)


__all__ = ["router"]
