"""一次性：用新版汇报口径重渲染指定任务的 summary（仅文案，不动业务数据）。"""

import asyncio
import sys

sys.path.insert(0, "/app/backend")

from app.core.job_agent.tasks.context import TaskContext  # noqa: E402
from app.core.job_agent.tasks.summary import SummaryService  # noqa: E402
from app.domain.models.agent_task import AgentTask  # noqa: E402
from app.infrastructure.database import async_session_factory  # noqa: E402


async def main(task_id: int) -> None:
    async with async_session_factory() as session:
        task = await session.get(AgentTask, task_id)
        if task is None:
            print("task not found", task_id)
            return
        ctx = TaskContext(task=task, session=session, stats=dict(task.stats or {}))
        summary = await SummaryService.build(task, ctx)
        task.summary_json = summary
        task.summary_text = SummaryService.render_text(summary)
        await session.commit()
        print(task.summary_text)


for arg in sys.argv[1:]:
    asyncio.run(main(int(arg)))
