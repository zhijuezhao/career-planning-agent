"""Agent 任务服务（F0）：创建、启动、重试、取消、stale 回收。"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.job_agent.tasks import TASK_REGISTRY, TaskRunner
from app.core.job_agent.tasks.cancel_flags import clear_cancel, request_cancel
from app.domain.models.agent_task import AgentTask, AgentTaskStep
from app.infrastructure.database import async_session_factory

#: 持有 asyncio task 的强引用，防止事件循环只保留弱引用导致任务被 GC。
_RUNNING: set[asyncio.Task] = set()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_task_key(task_type: str) -> str:
    return f"{task_type}-{uuid.uuid4().hex[:16]}"


async def create_task(
    session: AsyncSession,
    *,
    task_type: str,
    industry_code: str | None = None,
    adapter: str | None = None,
    input_data: dict | None = None,
    task_key: str | None = None,
    created_by: int | None = None,
    trigger: str = "manual",
) -> AgentTask:
    if task_type not in TASK_REGISTRY:
        raise ValueError(f"未知任务类型: {task_type}")
    task = AgentTask(
        task_key=task_key or _new_task_key(task_type),
        task_type=task_type,
        trigger=trigger,
        industry_code=industry_code,
        adapter=adapter,
        input=input_data or {},
        status="pending",
        created_by=created_by,
    )
    session.add(task)
    await session.flush()
    return task


async def list_tasks(
    session: AsyncSession,
    *,
    skip: int = 0,
    limit: int = 20,
    status: str | None = None,
    task_type: str | None = None,
) -> tuple[list[AgentTask], int]:
    query = select(AgentTask)
    count_query = select(func.count()).select_from(AgentTask)
    if status:
        query = query.where(AgentTask.status == status)
        count_query = count_query.where(AgentTask.status == status)
    if task_type:
        query = query.where(AgentTask.task_type == task_type)
        count_query = count_query.where(AgentTask.task_type == task_type)
    total = int((await session.execute(count_query)).scalar() or 0)
    rows = (
        await session.execute(
            query.order_by(AgentTask.id.desc()).offset(max(0, skip)).limit(min(max(limit, 1), 100))
        )
    ).scalars().all()
    await close_finished_reviews(session, list(rows))
    return list(rows), total


async def close_finished_reviews(session: AsyncSession, tasks: list[AgentTask]) -> int:
    """待审批但已没有待审样本的任务要收口，历史任务也能自动收尾。

    否则「待审批」会一直挂在运行记录里——审核早就做完了，列表却还在等人点。
    """
    ids = [task.id for task in tasks if task.status == "awaiting_review"]
    if not ids:
        return 0
    from app.domain.models.collect import CollectStaging
    from app.domain.services import collect_service

    pending = set(
        (
            await session.execute(
                select(CollectStaging.task_id)
                .where(CollectStaging.task_id.in_(ids), CollectStaging.status == "staged")
                .distinct()
            )
        ).scalars()
    )
    closed = await collect_service.close_review_if_done(
        session, {task_id for task_id in ids if task_id not in pending}
    )
    return len(closed)


async def get_task(session: AsyncSession, task_id: int) -> AgentTask | None:
    task = await session.get(AgentTask, task_id)
    if task is not None:
        await close_finished_reviews(session, [task])
    return task


async def get_steps(session: AsyncSession, task_id: int) -> list[AgentTaskStep]:
    return list(
        (
            await session.execute(
                select(AgentTaskStep)
                .where(AgentTaskStep.task_id == task_id)
                .order_by(AgentTaskStep.started_at, AgentTaskStep.id)
            )
        ).scalars()
    )


def schedule_task_run(task_id: int) -> None:
    """在当前事件循环创建后台任务；调用方负责先 commit（状态已落库）。"""
    task = asyncio.create_task(TaskRunner().run(task_id))
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)


async def start_task(session: AsyncSession, task_id: int) -> AgentTask:
    task = await session.get(AgentTask, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if task.status not in {"pending", "failed", "cancelled"}:
        raise ValueError(f"当前状态不可启动: {task.status}")
    if task.status != "pending":
        task.status = "pending"
        task.error = None
        task.progress = 0
    await session.commit()
    # 重试一个刚被取消的任务时，先把上一轮的取消标记清掉，否则新的一轮会被立刻打断。
    clear_cancel(task_id)
    schedule_task_run(task_id)
    return task


async def cancel_task(session: AsyncSession, task_id: int) -> AgentTask:
    task = await session.get(AgentTask, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if task.status not in {"pending", "running"}:
        raise ValueError(f"当前状态不可取消: {task.status}")
    # 先置内存标记：采集线程在下一个检查点会自己停下（线程无法被 task.cancel 打断）。
    # 只改数据库状态的话，任务会继续跑完并把状态写回 awaiting_review（S5 真机复现过）。
    request_cancel(task_id)
    task.status = "cancelled"
    task.finished_at = _now()
    await session.commit()
    return task


async def recover_stale_tasks(
    *,
    stale_after_s: int = 7200,
    session: AsyncSession | None = None,
) -> int:
    """把 running 且超时的任务标 failed；返回修复条数。"""
    async def _run(s: AsyncSession) -> int:
        cutoff = _now() - timedelta(seconds=max(1, stale_after_s))
        rows = list(
            (
                await s.execute(
                    select(AgentTask).where(
                        AgentTask.status == "running",
                        AgentTask.started_at.is_not(None),
                        AgentTask.started_at < cutoff,
                    )
                )
            ).scalars()
        )
        for task in rows:
            task.status = "failed"
            task.error = f"StaleTask: running 超过 {stale_after_s}s"
            task.finished_at = _now()
            task.progress = 100
            task.summary_json = {
                "headline": "任务超时未收尾，已自动标记失败",
                "bullets": [f"task_key={task.task_key}"],
                "actions": ["检查 worker 是否崩溃或任务是否卡住"],
                "warnings": [task.error],
                "metrics": {},
            }
            task.summary_text = task.summary_json["headline"]
        await s.commit()
        if rows:
            logger.warning("Recovered stale agent tasks | count={}", len(rows))
        return len(rows)

    if session is not None:
        return await _run(session)
    async with async_session_factory() as owned:
        return await _run(owned)


__all__ = [
    "cancel_task",
    "close_finished_reviews",
    "create_task",
    "get_steps",
    "get_task",
    "list_tasks",
    "recover_stale_tasks",
    "schedule_task_run",
    "start_task",
]
