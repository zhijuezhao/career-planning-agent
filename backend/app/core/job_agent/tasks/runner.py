"""任务执行器（F0）：状态机、步骤、超时、汇报。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from loguru import logger
from sqlalchemy import select

from app.config import get_settings
from app.core.job_agent.tasks.cancel_flags import TaskCancelled, clear_cancel, is_cancelled
from app.core.job_agent.tasks.context import TaskContext
from app.core.job_agent.tasks.registry import get_workflow
from app.core.job_agent.tasks.summary import SummaryService, log_summary
from app.domain.models.agent_task import AgentTask, AgentTaskStep
from app.infrastructure.database import async_session_factory
from app.utils.advisory_lock import release_task_lock, try_acquire_task_lock


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _rollback(session) -> None:
    try:
        await session.rollback()
    except Exception:  # noqa: BLE001 - 回滚本身失败也要继续把状态写出去
        logger.warning("TaskRunner rollback failed", exc_info=True)


async def _recover(session, task_id: int, task: AgentTask) -> AgentTask:
    """会话可能已被中途的 flush 错误污染：回滚后重新取一次任务对象再写状态。"""
    await _rollback(session)
    fresh = await session.get(AgentTask, task_id)
    return fresh if fresh is not None else task


class TaskRunner:
    """跑一个 agent_task；同一 task_key 用 PG advisory lock 防重复。"""

    async def run(self, task_id: int) -> None:
        settings = get_settings()
        async with async_session_factory() as session:
            task = await session.get(AgentTask, task_id)
            if task is None:
                logger.warning("TaskRunner: task not found | task_id={}", task_id)
                return
            if task.status not in {"pending", "failed", "awaiting_review"}:
                logger.info(
                    "TaskRunner: skip non-startable status | task_id={} | status={}",
                    task_id,
                    task.status,
                )
                return

            lock = await try_acquire_task_lock(task.task_key)
            if lock is None:
                logger.warning("TaskRunner: task lock busy | task_id={}", task_id)
                return

            ctx = TaskContext(task=task, session=session)
            cancelled = False
            try:
                task.status = "running"
                task.started_at = _now()
                task.finished_at = None
                task.error = None
                task.progress = 0
                await session.commit()

                workflow = get_workflow(task.task_type, ctx)
                await asyncio.wait_for(
                    workflow.run(),
                    timeout=max(1, settings.agent_task_max_runtime_s),
                )
                task.status = "awaiting_review" if ctx.needs_review else "completed"
            except TaskCancelled as exc:
                # 用户取消：不是故障，状态必须停在 cancelled，不能被后面的收尾覆盖成完成。
                cancelled = True
                task.status = "cancelled"
                task.error = None
                logger.info("TaskRunner cancelled | task_id={} | {}", task_id, exc)
            except asyncio.TimeoutError:
                task = await _recover(session, task_id, task)
                task.status = "failed"
                task.error = f"TimeoutError: 任务超过 {settings.agent_task_max_runtime_s}s"
                logger.warning("TaskRunner timeout | task_id={}", task_id)
            except Exception as exc:  # noqa: BLE001 - 任务失败必须落库可见
                # 步骤里 flush 过错误的会话是"污染"状态，直接写状态会再抛 PendingRollbackError，
                # 任务就会卡在 running 直到 stale 回收（S6 采集撞唯一键时真实出现过）。
                task = await _recover(session, task_id, task)
                task.status = "failed"
                task.error = f"{type(exc).__name__}: {exc}"[:2000]
                logger.exception("TaskRunner failed | task_id={}", task_id)
            finally:
                try:
                    # 取消可能发生在最后一个检查点之后：以标记为准兜一次底。
                    if is_cancelled(task_id):
                        cancelled = True
                    if cancelled:
                        task.status = "cancelled"
                    task.stats = dict(ctx.stats)
                    task.summary_json = await SummaryService.build(task, ctx)
                    task.summary_text = SummaryService.render_text(task.summary_json)
                    task.progress = 100
                    task.finished_at = _now()
                    await session.commit()
                    log_summary(task, task.summary_json)
                except Exception:  # noqa: BLE001 - 收尾写库失败也要留住状态
                    logger.exception("TaskRunner finalize failed | task_id={}", task_id)
                    await _rollback(session)
                    try:
                        recovered = await session.get(AgentTask, task_id)
                        if recovered is not None and recovered.status == "running":
                            recovered.status = "failed"
                            recovered.error = "收尾写库失败：详见后端日志"
                            recovered.progress = 100
                            recovered.finished_at = _now()
                            await session.commit()
                    except Exception:  # noqa: BLE001
                        logger.exception("TaskRunner finalize recovery failed | task_id={}", task_id)
                finally:
                    clear_cancel(task_id)
                    await release_task_lock(lock, task.task_key)

    async def rerun(self, task_id: int) -> None:
        """把 failed 任务重置为 pending 后再跑（API retry 使用）。"""
        async with async_session_factory() as session:
            task = await session.get(AgentTask, task_id)
            if task is None:
                raise ValueError("任务不存在")
            if task.status not in {"failed", "cancelled"}:
                raise ValueError(f"当前状态不可重试: {task.status}")
            task.status = "pending"
            task.error = None
            task.progress = 0
            await session.commit()
        await self.run(task_id)


def task_step_count(task: AgentTask, steps: list[AgentTaskStep]) -> int:
    """纯函数：用于 summary metrics。"""
    del task
    return len(steps)


async def load_steps(session, task_id: int) -> list[AgentTaskStep]:
    return list(
        (
            await session.execute(
                select(AgentTaskStep)
                .where(AgentTaskStep.task_id == task_id)
                .order_by(AgentTaskStep.started_at, AgentTaskStep.id)
            )
        ).scalars()
    )


__all__ = ["TaskRunner", "load_steps"]
