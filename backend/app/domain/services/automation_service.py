"""管理端自动化调度配置（F2/F3）。

使用已有 `job_update_schedules` 表，不新增 schema：
source_type = 采集适配器名（shixiseng / boss / zhaopin / boss_browser）
industry = 行业 code
keywords = 逗号分隔关键词

2026-12-10（S4.4）：`bosshunter` 不再单独跳过。采集浏览器已经进后端容器，
调度器可以直接跑 boss_browser；历史上写下的 `bosshunter` 配置自动映射过去，
不用人工改数据。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.job_agent.collect import adapters as _adapters  # noqa: F401 - 触发注册
from app.core.job_agent.collect.adapters.registry import available_sources
from app.core.job_agent.tasks.runner import TaskRunner
from app.domain.models.agent_task import AgentTask
from app.domain.models.scheduler import JobUpdateSchedule
from app.domain.services import agent_task_service
from app.infrastructure.database import async_session_factory
from app.utils.advisory_lock import release_key_lock, try_acquire_key_lock

#: 历史遗留的 source_type → 现在的适配器名。
#: 老配置不用改数据：建任务时映射过去，管理端下次保存时会被校验成新名字。
LEGACY_SOURCE_TYPES = {"bosshunter": "boss_browser"}


def normalize_source_type(value: str | None) -> str:
    """把用户填的 source_type 收敛成已注册的适配器名，收不拢就抛出可读原因。"""
    text = str(value or "").strip() or "shixiseng"
    text = LEGACY_SOURCE_TYPES.get(text, text)
    names = available_sources()
    if text not in names:
        raise ValueError(f"未知采集源：{value}；当前可用：{', '.join(names)}")
    return text


async def list_schedules(session: AsyncSession) -> list[JobUpdateSchedule]:
    return list(
        (
            await session.execute(
                select(JobUpdateSchedule).order_by(JobUpdateSchedule.id.desc())
            )
        ).scalars()
    )


async def create_schedule(session: AsyncSession, **data) -> JobUpdateSchedule:
    source_type = normalize_source_type(data.get("source_type"))
    schedule = JobUpdateSchedule(
        source_key=data["source_key"],
        source_name=data.get("source_name") or data["source_key"],
        source_type=source_type,
        industry=data.get("industry"),
        keywords=data.get("keywords"),
        interval_days=float(data.get("interval_days") or 7),
        is_active=bool(data.get("is_active", True)),
    )
    session.add(schedule)
    await session.flush()
    return schedule


async def update_schedule(session: AsyncSession, schedule_id: int, **data) -> JobUpdateSchedule:
    schedule = await session.get(JobUpdateSchedule, schedule_id)
    if schedule is None:
        raise ValueError("调度不存在")
    if data.get("source_type") is not None:
        data["source_type"] = normalize_source_type(data["source_type"])
    for key in ("source_name", "source_type", "industry", "keywords", "interval_days", "is_active"):
        if key in data and data[key] is not None:
            setattr(schedule, key, data[key])
    await session.flush()
    return schedule


async def archive_schedule(session: AsyncSession, schedule_id: int) -> JobUpdateSchedule:
    schedule = await session.get(JobUpdateSchedule, schedule_id)
    if schedule is None:
        raise ValueError("调度不存在")
    schedule.is_active = False
    await session.flush()
    return schedule


async def create_automation_task(
    session: AsyncSession,
    *,
    schedule: JobUpdateSchedule,
    titles: list[str],
    max_pages: int = 1,
) -> AgentTask:
    task = await agent_task_service.create_task(
        session,
        task_type="industry_automation",
        adapter=normalize_source_type(schedule.source_type),
        industry_code=schedule.industry,
        input_data={
            "schedule_id": schedule.id,
            "titles": titles,
            "max_pages": max_pages,
            "max_items": 50,
            "auto_pipeline": True,
        },
    )
    schedule.last_run_at = datetime.now(timezone.utc)
    await session.flush()
    return task


def schedule_task(task_id: int) -> None:
    task = asyncio.create_task(TaskRunner().run(task_id))
    task.add_done_callback(lambda _t: None)


async def run_schedule_now(session: AsyncSession, schedule_id: int) -> AgentTask:
    schedule = await session.get(JobUpdateSchedule, schedule_id)
    if schedule is None:
        raise ValueError("调度不存在")
    titles = [part.strip() for part in (schedule.keywords or "").split(",") if part.strip()]
    if not titles:
        titles = [schedule.source_name]
    task = await create_automation_task(session, schedule=schedule, titles=titles)
    await session.commit()
    schedule_task(task.id)
    logger.info("Automation task scheduled | schedule={} | task={}", schedule_id, task.id)
    return task


async def due_schedules(session: AsyncSession) -> list[JobUpdateSchedule]:
    now = datetime.now(timezone.utc)
    rows = list(
        (
            await session.execute(
                select(JobUpdateSchedule).where(JobUpdateSchedule.is_active.is_(True))
            )
        ).scalars()
    )
    due = []
    for row in rows:
        # 2026-12-10（S4.4）：不再跳过 bosshunter。采集浏览器已经进后端容器，
        # 容器里能直接跑 boss_browser（以前是"容器访问宿主 loopback 会 403"才跳过）。
        if row.last_run_at is None or row.last_run_at <= now - timedelta(days=row.interval_days):
            due.append(row)
    return due


async def run_due_schedules() -> int:
    """给调度器调用：为到期配置创建 Agent 任务（PG 锁保证多 worker 只跑一次）。"""
    lock = await try_acquire_key_lock("automation_scheduler")
    if lock is None:
        return 0
    try:
        async with async_session_factory() as session:
            due = await due_schedules(session)
            for schedule in due:
                try:
                    await run_schedule_now(session, schedule.id)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Automation schedule failed | id={} | {}", schedule.id, exc)
            return len(due)
    finally:
        await release_key_lock(lock, "automation_scheduler")


__all__ = [
    "LEGACY_SOURCE_TYPES",
    "create_automation_task",
    "create_schedule",
    "due_schedules",
    "list_schedules",
    "normalize_source_type",
    "run_due_schedules",
    "run_schedule_now",
    "update_schedule",
    "archive_schedule",
]
