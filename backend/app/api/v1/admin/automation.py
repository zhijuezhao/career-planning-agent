"""管理端行业自动化调度 API（F2/F3）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.admin.auth import require_admin
from app.domain.models.user import User
from app.domain.services import automation_service
from app.infrastructure.database import get_db
from app.schemas.automation import (
    AutomationRunResponse,
    AutomationScheduleCreate,
    AutomationScheduleListResponse,
    AutomationScheduleResponse,
    AutomationScheduleUpdate,
)

router = APIRouter()

#: 采集源在管理端的展示名（没写的就用适配器名）。
SOURCE_LABELS = {
    "shixiseng": "实习僧",
    "boss": "BOSS 直聘（接口）",
    "zhaopin": "智联招聘",
    "boss_browser": "BOSS 直聘（浏览器，需登录态）",
}


@router.get("/sources")
async def list_sources(current_user: User = Depends(require_admin)):
    """调度可选的采集源：前端下拉直接用这个，别在前端写死一份。"""
    from app.core.job_agent.collect.adapters.registry import available_sources

    return {
        "sources": [
            {
                "name": name,
                "label": SOURCE_LABELS.get(name, name),
                "requires_browser": name == "boss_browser",
                # 接口型 BOSS 也吃同一份登录态（登录窗口导出的 Cookie 文件）
                "requires_login": name in {"boss_browser", "boss"},
            }
            for name in available_sources()
        ]
    }


@router.get("/schedules", response_model=AutomationScheduleListResponse)
async def list_schedules(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = await automation_service.list_schedules(db)
    return AutomationScheduleListResponse(
        total=len(rows),
        items=[AutomationScheduleResponse.model_validate(row) for row in rows],
    )


@router.post(
    "/schedules",
    response_model=AutomationScheduleResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_schedule(
    data: AutomationScheduleCreate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        row = await automation_service.create_schedule(db, **data.model_dump())
        await db.commit()
        await db.refresh(row)
    except ValueError as exc:  # 采集源没注册：这是用户填错，返回 400 而不是 409
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 唯一键/字段错误返回 409
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return AutomationScheduleResponse.model_validate(row)


@router.patch("/schedules/{schedule_id}", response_model=AutomationScheduleResponse)
async def update_schedule(
    schedule_id: int,
    data: AutomationScheduleUpdate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        row = await automation_service.update_schedule(
            db, schedule_id, **data.model_dump(exclude_unset=True)
        )
        await db.commit()
        await db.refresh(row)
    except ValueError as exc:
        await db.rollback()
        # 采集源填错是用户输入问题（400）；调度不存在才是 404。
        code = 400 if "未知采集源" in str(exc) else 404
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return AutomationScheduleResponse.model_validate(row)


@router.delete("/schedules/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def archive_schedule(
    schedule_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        await automation_service.archive_schedule(db, schedule_id)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/schedules/{schedule_id}/run",
    response_model=AutomationRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_schedule(
    schedule_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        task = await automation_service.run_schedule_now(db, schedule_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return AutomationRunResponse(task_id=task.id, status=task.status)


@router.post("/run-due")
async def run_due(
    current_user: User = Depends(require_admin),
):
    count = await automation_service.run_due_schedules()
    return {"triggered": count}


__all__ = ["router"]
