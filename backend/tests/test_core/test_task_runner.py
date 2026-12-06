"""F0：任务 Runner 的状态机、步骤、汇报。"""

from __future__ import annotations

import asyncio
import time

from app.core.job_agent.tasks.registry import TASK_REGISTRY
from app.core.job_agent.tasks.runner import TaskRunner
from app.domain.models.agent_task import AgentTask, AgentTaskStep
from app.domain.services import agent_task_service
from sqlalchemy import delete, select
from tests.conftest import test_session_factory

_TS = str(int(time.time() * 1000))


def _run(coro):
    return asyncio.run(coro)


async def _cleanup(task_ids: list[int]) -> None:
    if not task_ids:
        return
    async with test_session_factory() as session:
        await session.execute(delete(AgentTaskStep).where(AgentTaskStep.task_id.in_(task_ids)))
        await session.execute(delete(AgentTask).where(AgentTask.id.in_(task_ids)))
        await session.commit()


def test_noop_task_completes_with_steps_and_summary():
    async def scenario():
        async with test_session_factory() as session:
            task = await agent_task_service.create_task(
                session, task_type="noop", input_data={"case": _TS}, created_by=1
            )
            await session.commit()
            task_id = task.id
        await TaskRunner().run(task_id)
        async with test_session_factory() as session:
            task = await session.get(AgentTask, task_id)
            steps = (
                await session.execute(
                    select(AgentTaskStep)
                    .where(AgentTaskStep.task_id == task_id)
                    .order_by(AgentTaskStep.id)
                )
            ).scalars().all()
            return task_id, task, list(steps)

    task_id, task, steps = _run(scenario())
    try:
        assert task.status == "completed"
        assert task.progress == 100
        assert len(steps) == 2
        assert [s.status for s in steps] == ["completed", "completed"]
        assert task.summary_json["headline"]
        assert task.summary_json["metrics"]["step_count"] == 2
        assert task.summary_text
    finally:
        _run(_cleanup([task_id]))


def test_workflow_failure_is_recorded_and_summarized():
    class BrokenWorkflow:
        def __init__(self, ctx):
            self.ctx = ctx

        async def run(self):
            async with self.ctx.step("prepare", "准备"):
                pass
            async with self.ctx.step("explode", "失败"):
                raise RuntimeError("boom")

    TASK_REGISTRY["test_broken"] = BrokenWorkflow

    async def scenario():
        async with test_session_factory() as session:
            task = await agent_task_service.create_task(session, task_type="test_broken")
            await session.commit()
            task_id = task.id
        await TaskRunner().run(task_id)
        async with test_session_factory() as session:
            task = await session.get(AgentTask, task_id)
            steps = (
                await session.execute(
                    select(AgentTaskStep)
                    .where(AgentTaskStep.task_id == task_id)
                    .order_by(AgentTaskStep.id)
                )
            ).scalars().all()
            return task_id, task, list(steps)

    task_id, task, steps = _run(scenario())
    try:
        assert task.status == "failed"
        assert "boom" in (task.error or "")
        assert [s.status for s in steps] == ["completed", "failed"]
        assert "失败" in task.summary_json["headline"]
        assert task.summary_json["bullets"]
    finally:
        TASK_REGISTRY.pop("test_broken", None)
        _run(_cleanup([task_id]))


def test_list_tasks_filters_type_and_status():
    async def scenario():
        async with test_session_factory() as session:
            task = await agent_task_service.create_task(session, task_type="noop")
            await session.commit()
            return task.id

    task_id = _run(scenario())
    try:
        async def query():
            async with test_session_factory() as session:
                items, total = await agent_task_service.list_tasks(
                    session, task_type="noop", status="pending", limit=100
                )
                return items, total

        items, total = _run(query())
        assert total >= 1
        assert any(item.id == task_id for item in items)
    finally:
        _run(_cleanup([task_id]))
