"""快照任务的**存取**（2026-10-26 审计 A）。

任务状态落 `snapshot_tasks` 表，而不是进程内存 dict。这样：

- 多 worker / 多副本：POST 与轮询在哪台机器都读得到同一个状态；
- 进程重启：行还在，轮询按超时把它判 `failed`，前端不会无限转圈；
- 轮询必须带 `user_id`：任务 id 是 uuid，但不能让 B 用户探到 A 用户的生成结果。

超时口径
--------
`SNAPSHOT_TASK_TIMEOUT_SECONDS`（默认 120s）远大于正常耗时（快照 = 一次 embedding，
通常 1–3s；日志实测最慢也在 20s 内）。超时的行由轮询**顺手**改成 failed ——
不需要后台清理进程，也不需要"最后一个人访问就永远卡住"。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models.snapshot_task import SnapshotTask

#: 超过这个时长还是 running → 判定超时（服务重启/任务丢失），转 failed 让前端可重试
SNAPSHOT_TASK_TIMEOUT_SECONDS = 120

_TIMEOUT_MESSAGE = "画像生成超时（服务可能已重启），请重试"

#: 失败原因入库前截断：堆栈/长文对前端没用，还会把日志里的 PII 带进库
_MAX_MESSAGE = 500


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def create_task(db: AsyncSession, user_id: int) -> SnapshotTask:
    """登记一个 running 任务并提交（先落库，再起后台任务）。"""
    task = SnapshotTask(task_id=uuid.uuid4().hex, user_id=user_id, status="running")
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


async def _update(**values) -> None:
    """后台任务用**独立 session** 改状态（请求 session 那时已经关闭）。"""
    from app.infrastructure.database import async_session_factory

    task_id = values.pop("task_id")
    async with async_session_factory() as session:
        await session.execute(
            update(SnapshotTask).where(SnapshotTask.task_id == task_id).values(**values)
        )
        await session.commit()


async def mark_done(task_id: str, snapshot_id: int) -> None:
    await _update(task_id=task_id, status="done", snapshot_id=snapshot_id, message=None)


async def mark_failed(task_id: str, message: str) -> None:
    await _update(task_id=task_id, status="failed", message=str(message)[:_MAX_MESSAGE])


async def get_task(db: AsyncSession, task_id: str, user_id: int) -> SnapshotTask | None:
    """读任务（限定本人）；`running` 且已超时 → 转 failed 后返回。

    超时判定放在读路径上：没有后台清理进程也不会卡死前端，且只在真的有人关心时
    才写一次库（绝大多数任务会在几秒内 done）。
    """
    task = (
        await db.execute(
            select(SnapshotTask).where(
                SnapshotTask.task_id == task_id,
                SnapshotTask.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if task is None:
        return None

    if task.status == "running" and task.created_at is not None:
        age = _utcnow() - task.created_at
        if age > timedelta(seconds=SNAPSHOT_TASK_TIMEOUT_SECONDS):
            logger.warning(
                "快照任务超时，标记失败 | task_id={} | age={}s", task_id, int(age.total_seconds())
            )
            task.status = "failed"
            task.message = _TIMEOUT_MESSAGE
            await db.commit()
            await db.refresh(task)
    return task


__all__ = [
    "SNAPSHOT_TASK_TIMEOUT_SECONDS",
    "create_task",
    "get_task",
    "mark_done",
    "mark_failed",
]
