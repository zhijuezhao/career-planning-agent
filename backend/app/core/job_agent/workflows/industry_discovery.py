"""AI 自主采集（S6）：不给关键词，先让模型定行业与岗位族，再自动采集入库。

分支与失败语义：
- 模型不可用 → 回落已有已批准岗位族（汇报里写明），不编造；
- 一个岗位族都没拿到 → 任务直接失败并说明"先去行业字典批一批岗位族"；
- 采集结果全被闸门拒 → 不算失败，任务完成，汇报里给拒收原因分布。
"""

from __future__ import annotations

from loguru import logger

from app.core.job_agent.tasks.context import TaskContext
from app.core.job_agent.tasks.registry import register_task
from app.core.job_agent.workflows.job_collect import JobCollectWorkflow
from app.domain.services import industry_discovery_service


@register_task("industry_discovery")
class IndustryDiscoveryWorkflow:
    def __init__(self, ctx: TaskContext):
        self.ctx = ctx

    async def run(self) -> None:
        payload = dict(self.ctx.task.input or {})
        async with self.ctx.step("discover_industries", "AI 发现行业与岗位族") as step:
            plan = await industry_discovery_service.discover_targets(
                self.ctx.session,
                hint=str(payload.get("hint") or ""),
                industry_limit=int(payload.get("industry_limit") or 2),
                family_limit=int(payload.get("family_limit") or 4),
            )
            families = plan["families"]
            self.ctx.stats["discovery"] = {
                "source": plan["source"],
                "industries": plan["industries"],
                "families": [{"id": row.id, "title": row.title} for row in families],
                "note": plan["note"],
            }
            step.stats = {
                "source": plan["source"],
                "industries": len(plan["industries"]),
                "families": len(families),
            }
            if plan["note"]:
                self.ctx.warning(plan["note"])
            if not families:
                raise ValueError(
                    "没有可采集的岗位族：模型没给出结果，行业字典里也没有已批准的岗位族。"
                    "请先在「行业与岗位族」生成并批准几个岗位族。"
                )
            await self.ctx.session.commit()
            logger.info(
                "Industry discovery | task={} | source={} | families={}",
                self.ctx.task.id,
                plan["source"],
                len(families),
            )

        # 复用岗位采集：family_ids 走已批准岗位族分支，auto_approve 直接进管线入库。
        payload["family_ids"] = [row.id for row in families]
        payload["auto_approve"] = True
        payload.setdefault("max_items", 20)
        payload.setdefault("max_pages", 1)
        payload.setdefault("city", "全国")
        self.ctx.task.input = payload
        await self.ctx.session.flush()

        await JobCollectWorkflow(self.ctx).run()
        # job_collect 在自动入库模式下已经把 needs_review 置 False；这里再兜一次底。
        if payload.get("auto_approve"):
            self.ctx.needs_review = False


__all__ = ["IndustryDiscoveryWorkflow"]
