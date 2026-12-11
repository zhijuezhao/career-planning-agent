"""任务上下文：步骤事件 + warning 收集（F0）。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.job_agent.tasks.cancel_flags import ensure_running
from app.domain.models.agent_task import AgentTask, AgentTaskStep


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class TaskContext:
    """一次任务运行的上下文。

    `step()` 是**唯一**写 agent_task_steps 的入口：进入写 running，正常退出写
    completed，异常/取消写 failed，保证步骤时间线不会丢。
    """

    task: AgentTask
    session: AsyncSession
    stats: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    needs_review: bool = False

    @asynccontextmanager
    async def step(self, key: str, name: str = "", **stats):
        # 被取消的任务不许再开新步骤：否则取消之后还会继续产生"已完成"的步骤记录。
        ensure_running(self.task.id, f"步骤 {key} 开始前")
        attempt = (
            await self.session.execute(
                select(func.count())
                .select_from(AgentTaskStep)
                .where(
                    AgentTaskStep.task_id == self.task.id,
                    AgentTaskStep.step_key == key,
                )
            )
        ).scalar() or 0
        row = AgentTaskStep(
            task_id=self.task.id,
            step_key=key,
            step_name=name or key,
            attempt=attempt + 1,
            status="running",
            stats=stats or None,
            started_at=_now(),
        )
        self.session.add(row)
        await self.session.flush()
        self.stats["step_count"] = int(self.stats.get("step_count", 0)) + 1
        if stats:
            self.stats.update(stats)

        try:
            yield row
        except BaseException as exc:  # 包含 CancelledError：步骤必须落 failed
            row.status = "failed"
            row.error = f"{type(exc).__name__}: {exc}"[:2000]
            row.finished_at = _now()
            await self.session.flush()
            raise
        else:
            row.status = "completed"
            row.finished_at = _now()
            if stats:
                row.stats = {**(row.stats or {}), **stats}
            await self.session.flush()

    def warning(self, message: str) -> None:
        """记录非致命问题；汇总会写进 warnings，任务仍然继续。"""
        text = str(message).strip()
        if not text:
            return
        self.warnings.append(text[:500])
        logger.warning("Task warning | task_id={} | {}", self.task.id, text[:300])


__all__ = ["TaskContext"]
