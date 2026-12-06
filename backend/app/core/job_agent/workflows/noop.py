"""内置 noop 工作流：F0 验收用（不接外部源，两步即可）。"""

from __future__ import annotations

from app.core.job_agent.tasks.context import TaskContext
from app.core.job_agent.tasks.registry import register_task


@register_task("noop")
class NoopWorkflow:
    def __init__(self, ctx: TaskContext):
        self.ctx = ctx

    async def run(self) -> None:
        async with self.ctx.step("init", "初始化", items=0):
            self.ctx.stats["items"] = 0
        async with self.ctx.step("finish", "完成"):
            self.ctx.stats["done"] = True


__all__ = ["NoopWorkflow"]
