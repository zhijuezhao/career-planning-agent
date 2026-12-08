"""行业自动化任务（F2/F3）：采集 → staging → 统一管线 → 聚合≥10。"""

from __future__ import annotations

from loguru import logger
from sqlalchemy import select

from app.core.job_agent.tasks.context import TaskContext
from app.core.job_agent.tasks.registry import register_task
from app.core.job_agent.workflows.job_collect import JobCollectWorkflow
from app.domain.models.collect import CollectStaging
from app.domain.services import collect_service


@register_task("industry_automation")
class IndustryAutomationWorkflow:
    """一个 Agent 任务跑完整个行业采集链路。

    - 采集只写 collect_staging；
    - 再由 collect_service.approve_staging 调统一管线；
    - 管线只写 raw，聚合按 min_postings=10 生成画像；
    - 任何一步失败都留在任务步骤/汇报里。
    """

    def __init__(self, ctx: TaskContext):
        self.ctx = ctx

    async def run(self) -> None:
        # 1) 采集：复用现有 job_collect 工作流，只产生 staging
        await JobCollectWorkflow(self.ctx).run()
        await self.ctx.session.commit()

        # 2) 管线：把本任务 staged 样本送回统一入口
        async with self.ctx.step("pipeline", "清洗/筛选/聚合"):
            rows = list(
                (
                    await self.ctx.session.execute(
                        select(CollectStaging).where(
                            CollectStaging.task_id == self.ctx.task.id,
                            CollectStaging.status == "staged",
                        )
                    )
                ).scalars()
            )
            ids = [row.id for row in rows]
            stats = await collect_service.approve_staging(self.ctx.session, ids, source="collect")
            self.ctx.stats["pipeline"] = stats
            logger.info("Industry automation pipeline | task={} | {}", self.ctx.task.id, stats)

        # 自动化模式不再要求人工再审；失败行已在 staging 留下 reject_code
        self.ctx.needs_review = False


__all__ = ["IndustryAutomationWorkflow"]
