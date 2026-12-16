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
        # 步骤一开始就落库：白板才能看到"现在在哪一步"，不然要等任务结束才有记录。
        await self._publish()

        try:
            yield row
        except BaseException as exc:  # 包含 CancelledError：步骤必须落 failed
            row.status = "failed"
            row.error = f"{type(exc).__name__}: {exc}"[:2000]
            row.finished_at = _now()
            try:
                await self.session.flush()
            except Exception:  # noqa: BLE001 - 会话可能已被中途 flush 错误污染
                await self._reset()
                row = await self.session.get(AgentTaskStep, row.id) or row
                row.status = "failed"
                row.error = f"{type(exc).__name__}: {exc}"[:2000]
                row.finished_at = _now()
                await self.session.flush()
            await self._publish()
            raise
        else:
            row.status = "completed"
            row.finished_at = _now()
            if stats:
                row.stats = {**(row.stats or {}), **stats}
            await self.session.flush()
            await self._publish()

    async def _publish(self) -> None:
        """把步骤与粗进度提交出去，让白板能边跑边看；失败不打断业务。"""
        try:
            done = int(self.stats.get("step_count", 0))
            # 粗略进度：每完成一步推进 20%，收尾由 runner 置 100
            self.task.progress = min(90, max(self.task.progress or 0, done * 20))
            await self.session.commit()
        except Exception:  # noqa: BLE001
            logger.warning("TaskContext publish failed | task_id={}", self.task.id)

    async def _reset(self) -> None:
        try:
            await self.session.rollback()
        except Exception:  # noqa: BLE001
            logger.warning("TaskContext rollback failed | task_id={}", self.task.id)

    def warning(self, message: str) -> None:
        """记录非致命问题；汇总会写进 warnings，任务仍然继续。"""
        text = str(message).strip()
        if not text:
            return
        self.warnings.append(text[:500])
        logger.warning("Task warning | task_id={} | {}", self.task.id, text[:300])


__all__ = ["TaskContext"]
