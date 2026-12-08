"""采集暂存审批服务（F2）：staged 样本 → 统一管线 → raw → 聚合画像。

硬规则（用户 2026-12-08）：审批不得直接 `upsert_job_profile`；必须走
`run_rows_pipeline`（清洗/去重/质检/抽取），随后由 `aggregate_roles(min_postings=10)`
按岗位组生成画像。低于 10 条样本的组只保留 raw，不生成正式画像。
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dedup_keys import normalise_title
from app.core.job_agent.collect.gates import is_computer_title
from app.core.job_agent.graphs.import_pipeline import run_rows_pipeline
from app.domain.models.collect import CollectStaging
from app.domain.services.job_aggregate_service import aggregate_roles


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
        "collector": "collect",
        "posted_at": row.posted_at,
        "salary_min_monthly": row.salary_min_monthly,
        "salary_max_monthly": row.salary_max_monthly,
        "employment_type": row.employment_type,
        "quality_grade": "B",
    }


async def approve_staging(
    session: AsyncSession, ids: list[int], *, source: str = "collect"
) -> dict[str, int]:
    """把 staged 样本送回统一管线；聚合≥10 后才会产生正式画像。"""
    if not ids:
        return {"accepted": 0, "rejected": 0, "skipped": 0}
    rows = list(
        (
            await session.execute(select(CollectStaging).where(CollectStaging.id.in_(ids)))
        ).scalars()
    )
    pending = [row for row in rows if row.status == "staged"]
    skipped = len(rows) - len(pending)
    if not pending:
        return {"accepted": 0, "rejected": 0, "skipped": skipped}

    # 采集/审批双入口都做岗位类型门禁，避免宽关键词混入主播/销售等非目标岗位。
    wrong_role = [row for row in pending if not is_computer_title(str(row.title or ""))]
    for row in wrong_role:
        row.status = "rejected"
        row.reject_code = "not_computer_role"
        row.reject_reason = "非计算机岗位"
    pending = [row for row in pending if is_computer_title(str(row.title or ""))]
    if not pending:
        await session.flush()
        return {"accepted": 0, "rejected": len(wrong_role), "skipped": skipped}

    payloads = [_row_data(row, source) for row in pending]
    title_keys = {
        normalise_title(str(item.get("title") or "")) for item in payloads if item.get("title")
    }
    try:
        state = await run_rows_pipeline(
            payloads,
            source=source,
            quality_mode="rule",
            skip_link_enrich=True,
            skip_portrait=True,
            raw_only=True,
        )
    except Exception as exc:  # noqa: BLE001 - 批次失败要显式落在 staging
        for row in pending:
            row.status = "rejected"
            row.reject_code = "pipeline_failed"
            row.reject_reason = str(exc)[:200]
        await session.flush()
        return {"accepted": 0, "rejected": len(pending), "skipped": skipped}

    # 聚合是画像的唯一入口；不足 10 条的组会留在 raw，不生成空壳 profile。
    aggregate_stats = await aggregate_roles(session, titles=title_keys, min_postings=10)
    for row in pending:
        row.status = "accepted"
        row.quality_grade = "B"
    await session.flush()
    return {
        "accepted": len(pending),
        "rejected": 0,
        "skipped": skipped,
        "raw_written": int((state.get("persist_stats") or {}).get("raw_written") or 0),
        "profiles": int(aggregate_stats.get("ok") or 0),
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
                    CollectStaging.id.in_(ids), CollectStaging.status == "staged"
                )
            )
        ).scalars()
    )
    for row in rows:
        row.status = "rejected"
        row.reject_code = "manual"
        row.reject_reason = reason[:200]
    await session.flush()
    return len(rows)


__all__ = ["approve_staging", "list_staging", "reject_staging", "staging_counts"]
