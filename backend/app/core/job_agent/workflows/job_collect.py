"""岗位采集工作流（F2）：目标 → 适配器 → 闸门 → collect_staging。"""

from __future__ import annotations

import hashlib
from typing import Any

from loguru import logger
from sqlalchemy import select

from app.config import get_settings
from app.core.job_agent.collect import adapters  # noqa: F401 - 触发注册
from app.core.job_agent.collect.adapters.registry import get_source
from app.core.job_agent.collect.gates import screen
from app.core.job_agent.collect.types import CollectTarget, RawJobRow
from app.core.job_agent.tasks.cancel_flags import ensure_running
from app.core.job_agent.tasks.context import TaskContext
from app.core.job_agent.tasks.registry import register_task
from app.domain.models.collect import CollectStaging, JobFamily


def _dedup_key(row: RawJobRow) -> str:
    return hashlib.sha256(f"{row.source_url}|{row.title}".encode()).hexdigest()[:64]


@register_task("job_collect")
class JobCollectWorkflow:
    def __init__(self, ctx: TaskContext):
        self.ctx = ctx

    async def _targets(self) -> list[CollectTarget]:
        settings = get_settings()
        task = self.ctx.task
        payload: dict[str, Any] = task.input or {}
        targets: list[CollectTarget] = []
        family_ids = payload.get("family_ids") or []
        if family_ids:
            rows = list(
                (
                    await self.ctx.session.execute(
                        select(JobFamily).where(
                            JobFamily.id.in_(family_ids),
                            JobFamily.is_active.is_(True),
                            JobFamily.status == "approved",
                        )
                    )
                ).scalars()
            )
            for row in rows:
                targets.append(
                    CollectTarget(
                        task_id=task.id,
                        industry_code=row.industry_code,
                        family_id=row.id,
                        title=row.title,
                        aliases=list(row.aliases or []),
                        city=payload.get("city") or "全国",
                        max_items=int(payload.get("max_items") or settings.collect_max_items_per_task),
                        max_pages=int(payload.get("max_pages") or settings.collect_max_pages),
                    )
                )
        for title in payload.get("titles") or []:
            text = str(title).strip()
            if text:
                targets.append(
                    CollectTarget(
                        task_id=task.id,
                        industry_code=task.industry_code or payload.get("industry_code") or "",
                        title=text,
                        city=payload.get("city") or "全国",
                        max_items=int(payload.get("max_items") or settings.collect_max_items_per_task),
                        max_pages=int(payload.get("max_pages") or settings.collect_max_pages),
                    )
                )
        return targets

    async def run(self) -> None:
        settings = get_settings()
        async with self.ctx.step("load_targets", "加载采集目标"):
            targets = await self._targets()
            self.ctx.stats["targets"] = len(targets)
            if not targets:
                raise ValueError("没有可采集目标：请传入已通过岗位族 family_ids 或 titles")

        adapter_name = self.ctx.task.adapter or "shixiseng"
        adapter = get_source(adapter_name)
        collected = staged = rejected = 0
        async with self.ctx.step("fetch_and_stage", "抓取与暂存"):
            for target in targets:
                ensure_running(self.ctx.task.id, "采集目标开始前")
                rows = await adapter.fetch(target)
                # 采集线程可能刚被取消：这时返回的行一律不许落库（S5 验收里取消后仍写了 15 条）。
                ensure_running(self.ctx.task.id, "采集结果写入前")
                collected += len(rows)
                for row in rows:
                    ok, code, reason = screen(row)
                    item = CollectStaging(
                        task_id=self.ctx.task.id,
                        source_url=row.source_url,
                        source_domain=row.source_domain,
                        family_id=target.family_id,
                        title=row.title,
                        company=row.company,
                        city=row.city,
                        salary=row.salary,
                        salary_min_monthly=row.salary_min_monthly,
                        salary_max_monthly=row.salary_max_monthly,
                        industry=row.industry,
                        industry_code=row.industry_code,
                        description=row.description,
                        requirements=row.requirements,
                        posted_at=row.posted_at,
                        expire_at=row.expire_at,
                        employment_type=row.employment_type,
                        raw_payload=row.raw_payload,
                        dedup_key=_dedup_key(row),
                        status="staged" if ok else "rejected",
                        reject_code=code,
                        reject_reason=reason,
                    )
                    self.ctx.session.add(item)
                    if ok:
                        staged += 1
                    else:
                        rejected += 1
                await self.ctx.session.flush()
                logger.info(
                    "Collect target done | source={} | title={} | rows={}",
                    adapter_name,
                    target.title,
                    len(rows),
                )

        self.ctx.stats.update(
            {
                "adapter": adapter_name,
                "collected": collected,
                "staged": staged,
                "rejected": rejected,
                "thresholds": {
                    "min_description_chars": settings.collect_min_description_chars,
                    "max_items": max((target.max_items for target in targets), default=0),
                },
            }
        )
        self.ctx.needs_review = True


__all__ = ["JobCollectWorkflow"]
