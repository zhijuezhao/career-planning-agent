"""画像缺口 → 自动补采任务（2026-12-16）。

**为什么需要**：采集任务内部已经能"不够就回头补"（`JobCollectWorkflow._fill_quota`），
但人工审核那条路（采集 → 待审 → 管理员点通过）没有采集任务在跑 —— 通过之后还差
2 条的岗位组，如果没人再起一条采集任务，就永远空着。

所以审批通过时若还算出缺口，这里把缺口翻译成一条新的 `job_collect` 任务：
差几条让 `max_items` 抓几条（乘上损耗系数），补完照常进待审。

三道护栏，杜绝"永远补、永远待审"的死循环：

* **层数上限**（`collect_quota_followup_max_depth`，默认 2）：原任务 depth=0 → 补采 1 → 补采 2 就停；
* **同源去重**：同一条原任务已有未结束的补采任务（pending/running/awaiting_review）时不再新建；
* **名额上限**：一次最多 `collect_quota_max_targets` 个岗位，单个岗位按 need×系数 条去抓。
"""

from __future__ import annotations

from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.domain.models.agent_task import AgentTask

__all__ = ["enqueue_quota_followup"]

#: 这些状态的补采任务还没"结束"，不需要再建一条重复的
_OPEN_STATUSES = ("pending", "running", "awaiting_review")


async def enqueue_quota_followup(
    session: AsyncSession,
    *,
    source_task: AgentTask | None,
    shortages: list[dict[str, Any]],
    created_by: int | None = None,
) -> AgentTask | None:
    """按缺口建一条补采任务（只加入 session，不提交、不启动 —— 由调用方决定）。

    返回新建的 `AgentTask`；不需要 / 不该补时返回 None。
    """
    settings = get_settings()
    if not bool(getattr(settings, "collect_quota_fill_enabled", True)):
        return None
    max_depth = int(getattr(settings, "collect_quota_followup_max_depth", 2) or 0)
    if max_depth <= 0 or not shortages or source_task is None:
        return None

    source_input: dict[str, Any] = dict(source_task.input or {})
    depth = int(source_input.get("quota_followup_depth") or 0)
    if depth >= max_depth:
        logger.info(
            "Quota followup skipped (max depth) | source_task={} | depth={} | max={}",
            source_task.id,
            depth,
            max_depth,
        )
        return None

    # 同源去重：已有没跑完的补采任务 → 不重复建（否则每点一次通过就多一条）
    open_tasks = list(
        (
            await session.execute(
                select(AgentTask).where(
                    AgentTask.task_type == "job_collect",
                    AgentTask.status.in_(_OPEN_STATUSES),
                )
            )
        )
        .scalars()
        .all()
    )
    for task in open_tasks:
        if int((task.input or {}).get("quota_followup_from") or 0) == source_task.id:
            return None

    max_targets = max(1, int(getattr(settings, "collect_quota_max_targets", 8) or 8))
    factor = max(1, int(getattr(settings, "collect_quota_target_multiplier", 3) or 3))
    gaps = [item for item in shortages if item.get("title") and int(item.get("need") or 0) > 0]
    gaps.sort(key=lambda item: -int(item.get("need") or 0))
    gaps = gaps[:max_targets]
    if not gaps:
        return None

    titles = [str(item["title"]).strip() for item in gaps]
    max_items = max(int(item.get("need") or 0) for item in gaps) * factor
    city = str(source_input.get("city") or "全国")

    # 延迟导入：避免 services ↔ agent_task_service 的循环导入
    from app.domain.services import agent_task_service

    task = await agent_task_service.create_task(
        session,
        task_type="job_collect",
        industry_code=source_task.industry_code,
        adapter=source_task.adapter,
        input_data={
            "titles": titles,
            "city": city,
            "max_items": max(1, max_items),
            "max_pages": 1,
            "auto_approve": bool(source_input.get("auto_approve") or source_input.get("auto_ingest")),
            "quota_followup_from": source_task.id,
            "quota_followup_depth": depth + 1,
        },
        created_by=created_by if created_by is not None else source_task.created_by,
        trigger="quota_followup",
    )
    logger.info(
        "Quota followup task created | task={} | source={} | titles={} | max_items={} | depth={}",
        task.id,
        source_task.id,
        titles,
        max_items,
        depth + 1,
    )
    return task
