"""采集暂存审批服务（F2）：staged → raw/profile，或 rejected。"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models.collect import CollectStaging, JobProfileIndustry
from app.domain.services.job_persist_service import upsert_job_profile, write_raw_job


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


async def approve_staging(
    session: AsyncSession, ids: list[int], *, source: str = "collect"
) -> dict[str, int]:
    """把 staged 样本写入 raw + 画像；逐行容错，重复审批幂等跳过。"""
    if not ids:
        return {"accepted": 0, "rejected": 0, "skipped": 0}
    rows = list(
        (
            await session.execute(select(CollectStaging).where(CollectStaging.id.in_(ids)))
        ).scalars()
    )
    accepted = rejected = skipped = 0
    for row in rows:
        if row.status == "accepted":
            skipped += 1
            continue
        if row.status != "staged":
            skipped += 1
            continue
        data = {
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
        try:
            await write_raw_job(session, data)
            profile, _created = await upsert_job_profile(session, data)
            if row.industry_code:
                link = (
                    await session.execute(
                        select(JobProfileIndustry).where(
                            JobProfileIndustry.job_profile_id == profile.id,
                            JobProfileIndustry.industry_code == row.industry_code,
                        )
                    )
                ).scalar_one_or_none()
                if link is None:
                    link = JobProfileIndustry(
                        job_profile_id=profile.id,
                        industry_code=row.industry_code,
                        posting_count=1,
                        share=1,
                    )
                    session.add(link)
                else:
                    link.posting_count += 1
        except Exception as exc:  # noqa: BLE001 - 单行失败不拖垮整批
            row.status = "rejected"
            row.reject_code = "llm_failed" if "合规" not in str(exc) else "blocked_page"
            row.reject_reason = str(exc)[:200]
            rejected += 1
        else:
            row.status = "accepted"
            accepted += 1
    await session.flush()
    return {"accepted": accepted, "rejected": rejected, "skipped": skipped}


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
