"""采集暂存审批服务（F2）：staged 样本 → 统一管线 → raw → 聚合画像。

硬规则（用户 2026-12-08）：审批不得直接 `upsert_job_profile`；必须走
`run_rows_pipeline`（清洗/去重/质检/抽取），随后由 `aggregate_roles` 按岗位组生成画像。
阈值取 `aggregate_min_postings`（2026-12-16 从 10 降到 5）：不足的组只保留 raw，
由 `profile_quota_service` 算出"还差几条"、回头补采，凑满再聚合。

2026-12-15（S6）：审批语义修正
- 管理端点「通过」= 人的判断优先。以前这里又跑一次 `is_computer_title` 把人工通过的
  样本改判成 rejected（`not_computer_role`），管理员看到"点了通过没生效"。
  现在只把门禁意见作为提示回传（`flagged`），不再否决人工决定。
- `manual=True` 时被采集闸门拒掉的样本也可以人工翻案（原本 rejected 永远动不了）。
- 审批/拒绝后若该任务没有 `staged` 了，任务从 `awaiting_review` 自动收口成 `completed`，
  否则任务会永远挂在「待审批」。

2026-12-16：全行业放开
- 采集不再只收计算机岗位：`is_computer_title` 门禁（自动挡 `not_computer_role` 拒收、
  人工挡降 C 标记）已移除，任何行业只要过质量闸门都能暂存、入库。
- `flagged` 字段保留返回（恒为 0），兼容管理端/前端旧字段。
"""

from __future__ import annotations

from datetime import datetime, timezone

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.dedup_keys import normalise_title
from app.core.job_agent.graphs.import_pipeline import run_rows_pipeline
from app.core.job_agent.tasks.summary import SummaryService
from app.domain.models.agent_task import AgentTask
from app.domain.models.collect import CollectStaging
from app.domain.services.job_aggregate_service import aggregate_roles
from app.domain.services.profile_quota_service import shortage_report
from app.domain.services.quota_followup_service import enqueue_quota_followup

#: 允许人工翻案的状态：采集闸门拒掉的也能改判，但已通过的不能重复入库。
MANUAL_OVERRIDABLE = {"staged", "rejected"}


async def list_staging(
    session: AsyncSession,
    *,
    task_id: int | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[CollectStaging]:
    query = select(CollectStaging).order_by(CollectStaging.id.desc())
    if task_id is not None:
        query = query.where(CollectStaging.task_id == task_id)
    if status:
        query = query.where(CollectStaging.status == status)
    return list((await session.execute(query.limit(min(max(limit, 1), 200)))).scalars())


async def get_staging(session: AsyncSession, staging_id: int) -> CollectStaging | None:
    return await session.get(CollectStaging, staging_id)


async def pending_review(session: AsyncSession) -> dict:
    """待审队列：按 staged 样本行统计，而不是只看任务状态。

    为什么不能只看 `status == awaiting_review`：历史任务的失败/完成状态会和遗留的
    staged 行对不上（2026-12-15 库里就有两个 failed 任务还挂着 22 条待审），
    那样管理员永远看不到它们。有 staged 行 = 有活要人判。
    """
    rows = (
        await session.execute(
            select(
                CollectStaging.task_id,
                func.count().label("count"),
                func.min(CollectStaging.created_at).label("oldest"),
            )
            .where(CollectStaging.status == "staged")
            .group_by(CollectStaging.task_id)
        )
    ).all()
    if not rows:
        return {"total_tasks": 0, "total_samples": 0, "tasks": []}
    task_ids = [row.task_id for row in rows]
    tasks = {
        task.id: task
        for task in (
            await session.execute(select(AgentTask).where(AgentTask.id.in_(task_ids)))
        ).scalars()
    }
    items = []
    for row in rows:
        task = tasks.get(row.task_id)
        items.append(
            {
                "task_id": row.task_id,
                "task_key": task.task_key if task else None,
                "task_type": task.task_type if task else None,
                "status": task.status if task else None,
                "count": int(row.count),
                "oldest_at": row.oldest,
            }
        )
    items.sort(key=lambda item: item["oldest_at"] or datetime.min.replace(tzinfo=timezone.utc))
    return {
        "total_tasks": len(items),
        "total_samples": sum(item["count"] for item in items),
        "tasks": items,
    }


async def staging_counts(session: AsyncSession, task_id: int) -> dict[str, int]:
    rows = (
        await session.execute(
            select(CollectStaging.status, func.count())
            .where(CollectStaging.task_id == task_id)
            .group_by(CollectStaging.status)
        )
    ).all()
    return {status: int(count) for status, count in rows}


def _row_data(row: CollectStaging, source: str) -> dict:
    return {
        "title": row.title,
        "company": row.company,
        "city": row.city,
        "salary": row.salary,
        "industry": row.industry,
        "industry_code": row.industry_code,
        "description": row.description,
        "requirements": row.requirements,
        "source": source,
        "source_url": row.source_url,
        "source_domain": row.source_domain,
        "task_id": row.task_id,
        # 岗位树：招聘归属的细分岗位族（采集目标是岗位族时暂存行就带着它）
        "family_id": getattr(row, "family_id", None),
        "collector": "collect",
        "posted_at": row.posted_at,
        "salary_min_monthly": row.salary_min_monthly,
        "salary_max_monthly": row.salary_max_monthly,
        "employment_type": row.employment_type,
        "quality_grade": row.quality_grade or "B",
    }


async def approve_staging(
    session: AsyncSession,
    ids: list[int],
    *,
    source: str = "collect",
    manual: bool = False,
) -> dict:
    """把样本送回统一管线；凑满 `aggregate_min_postings`（默认 5）条才产生正式画像。

    `manual=True`：管理端人工审批 —— 人的判断优先，被闸门拒掉的样本也可以翻案。
    全行业放开：不再按"是否计算机岗位"否决或降级，任何行业都能入库。
    """
    if not ids:
        return {"accepted": 0, "rejected": 0, "skipped": 0, "flagged": 0}
    rows = list(
        (
            await session.execute(select(CollectStaging).where(CollectStaging.id.in_(ids)))
        ).scalars()
    )
    allowed = MANUAL_OVERRIDABLE if manual else {"staged"}
    pending = [row for row in rows if row.status in allowed]
    skipped = len(rows) - len(pending)
    if not pending:
        return {"accepted": 0, "rejected": 0, "skipped": skipped, "flagged": 0}

    payloads = [_row_data(row, source) for row in pending]
    title_keys = {
        normalise_title(str(item.get("title") or "")) for item in payloads if item.get("title")
    }
    flagged_ids: set[int] = set()

    # 分批跑：一批 200 条一次性送进管线，等于把 200 次 LLM 调用塞进一个事务，
    # 一旦中途失败整批都得回滚（真机：一批 24 条要 290~350 秒）。按批提交后
    # 失败只影响这一批，前面成功的照样留在库里，也能顺便刷新进度。
    batch_size = max(1, int(getattr(get_settings(), "collect_review_batch_size", 25) or 25))
    accepted = 0
    raw_written = 0
    for start in range(0, len(pending), batch_size):
        chunk = pending[start : start + batch_size]
        chunk_payloads = [_row_data(row, source) for row in chunk]
        try:
            state = await run_rows_pipeline(
                chunk_payloads,
                source=source,
                quality_mode="rule",
                skip_link_enrich=True,
                skip_portrait=True,
                raw_only=True,
            )
        except Exception as exc:  # noqa: BLE001 - 单批失败只影响这一批
            for row in chunk:
                row.status = "rejected"
                row.reject_code = "pipeline_failed"
                row.reject_reason = str(exc)[:200]
            logger.warning(
                "审批入库单批失败 | 批次={}-{} | error={}",
                chunk[0].id,
                chunk[-1].id,
                exc,
            )
            await session.flush()
            continue

        raw_written += int((state.get("persist_stats") or {}).get("raw_written") or 0)
        for row in chunk:
            row.status = "accepted"
            row.quality_grade = "B"
            row.reject_code = None
            row.reject_reason = None
        accepted += len(chunk)
        await session.flush()

    # 聚合是画像的唯一入口；凑够 `aggregate_min_postings`（默认 5）条的组才生成画像，
    # 不足的留在 raw 等下一次采集补齐（见 `profile_quota_service`：不够就回头补采）。
    min_postings = int(getattr(get_settings(), "aggregate_min_postings", 5) or 5)
    aggregate_stats = await aggregate_roles(session, titles=title_keys, min_postings=min_postings)
    await session.flush()
    # 还差几条：把缺口交回调用方，管理端才能显示"会计 3/5 还差 2 条"，
    # 而不是只看到一个"通过 20 条、画像 0 个"的黑箱结果。
    try:
        report = await shortage_report(session, min_postings=min_postings, titles=title_keys or None)
        shortages = [
            {"title": item["title"], "have": item["have"], "need": item["need"]}
            for item in report["groups"]
            if int(item["need"]) > 0
        ]
    except Exception as exc:  # noqa: BLE001 - 算缺口失败不该让入库回滚
        logger.warning("审批后算画像缺口失败 | titles={} | error={}", len(title_keys), exc)
        shortages = []
    # 人工审核这条路没有采集任务在跑：缺口在这里翻译成一条补采任务（差几条补几条），
    # 否则这些组会一直空着等不到人。"自动入库"在采集任务内部已经补过，这里不再建。
    followup_task_id: int | None = None
    if manual and shortages:
        try:
            source_task = await session.get(AgentTask, pending[0].task_id) if pending[0].task_id else None
            followup = await enqueue_quota_followup(
                session, source_task=source_task, shortages=shortages
            )
            if followup is not None:
                followup_task_id = followup.id
        except Exception as exc:  # noqa: BLE001 - 建补采任务失败不该让入库回滚
            logger.warning("建补采任务失败（缺口仍会回传前端）| error={}", exc)
    await close_review_if_done(session, {row.task_id for row in rows})
    return {
        "accepted": accepted,
        "rejected": len(pending) - accepted,
        "skipped": skipped,
        "flagged": len(flagged_ids),
        "raw_written": raw_written,
        "profiles": int(aggregate_stats.get("ok") or 0),
        "shortages": shortages,
        "followup_task_id": followup_task_id,
    }


async def reject_staging(
    session: AsyncSession, ids: list[int], *, reason: str = "manual"
) -> int:
    if not ids:
        return 0
    rows = list(
        (
            await session.execute(
                select(CollectStaging).where(
                    CollectStaging.id.in_(ids), CollectStaging.status.in_(MANUAL_OVERRIDABLE)
                )
            )
        ).scalars()
    )
    for row in rows:
        row.status = "rejected"
        row.reject_code = "manual"
        row.reject_reason = reason[:200]
    await session.flush()
    if rows:
        await close_review_if_done(session, {row.task_id for row in rows})
    return len(rows)


async def close_review_if_done(session: AsyncSession, task_ids: set[int]) -> list[int]:
    """任务没有待审样本了就把 `awaiting_review` 收口成 `completed`。

    不做这一步，任务会永远显示「待审批」——管理端看到的就是"审完了还挂着"。
    返回真正被收口的任务 id。

    批量查询：待审计数、任务状态、审核结果统计各 1 条 SQL（原先每个任务 4 条），
    一次批量审批 25 个任务时从 ~100 次查询降到 3 次。
    """
    ids = sorted({int(tid) for tid in task_ids if tid})
    if not ids:
        return []
    pending_task_ids = set(
        (
            await session.execute(
                select(CollectStaging.task_id)
                .where(CollectStaging.task_id.in_(ids), CollectStaging.status == "staged")
                .group_by(CollectStaging.task_id)
            )
        ).scalars()
    )
    candidates = [tid for tid in ids if tid not in pending_task_ids]
    if not candidates:
        return []
    tasks = {
        task.id: task
        for task in (
            await session.execute(select(AgentTask).where(AgentTask.id.in_(candidates)))
        ).scalars()
    }
    waiting_ids = [
        tid
        for tid in candidates
        if tid in tasks and tasks[tid].status == "awaiting_review"
    ]
    if not waiting_ids:
        return []
    review_by_task: dict[int, dict[str, int]] = {}
    for task_id, status, count in (
        await session.execute(
            select(CollectStaging.task_id, CollectStaging.status, func.count())
            .where(CollectStaging.task_id.in_(waiting_ids))
            .group_by(CollectStaging.task_id, CollectStaging.status)
        )
    ).all():
        review_by_task.setdefault(int(task_id), {})[str(status)] = int(count)

    closed: list[int] = []
    for task_id in waiting_ids:
        task = tasks[task_id]
        review = review_by_task.get(task_id, {})
        accepted = int(review.get("accepted") or 0)
        rejected = int(review.get("rejected") or 0)
        task.status = "completed"
        task.progress = 100
        task.stats = {**(task.stats or {}), "review": review}
        summary = dict(task.summary_json or {})
        bullets = [
            bullet
            for bullet in (summary.get("bullets") or [])
            if "审批暂存样本" not in str(bullet)
        ]
        bullets.append(f"审核完成：通过 {accepted} 条、拒绝 {rejected} 条")
        summary["bullets"] = bullets
        headline = str(summary.get("headline") or "").replace("（待审核）", "（已完成）")
        summary["headline"] = (
            f"{headline}·审核完成 通过 {accepted} / 拒绝 {rejected}"
            if headline
            else f"审核完成：通过 {accepted} 条、拒绝 {rejected} 条"
        )
        summary["actions"] = [
            action
            for action in (summary.get("actions") or [])
            if "审批" not in str(action)
        ]
        task.summary_json = summary
        task.summary_text = SummaryService.render_text(summary)
        closed.append(task_id)
    if closed:
        await session.flush()
    return closed

__all__ = [
    "approve_staging",
    "close_review_if_done",
    "get_staging",
    "list_staging",
    "pending_review",
    "reject_staging",
    "staging_counts",
]
