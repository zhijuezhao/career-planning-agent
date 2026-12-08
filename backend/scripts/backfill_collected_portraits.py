"""回填采集画像（2026-12-08 F2 修复）。

问题：F2 早期审批走 `write_raw_job + upsert_job_profile` 快捷路径，没有调用
`portrait_builder`，导致新采集画像只有标题/薪资，summary/outlook/portrait_meta 为空。

本脚本只处理 portrait_meta 为空（或 summary 为空）的画像：从 raw 行拼回岗位数据，
调用同一个 portrait_builder，成功后用 apply_job_portrait 写入；失败只记录，不伪造。

用法：
    cd backend
    python scripts/backfill_collected_portraits.py --dry-run --limit 5
    python scripts/backfill_collected_portraits.py --limit 50
"""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.core.job_agent.tools.portrait_builder import portrait_builder
from app.domain.models.job import JobProfile, JobRawData
from app.domain.services.job_persist_service import apply_job_portrait
from app.infrastructure.database import async_session_factory
from loguru import logger
from sqlalchemy import select


def _raw_text(rows: list[JobRawData], field: str) -> str:
    return "\n".join(str(getattr(row, field) or "") for row in rows if getattr(row, field))


async def backfill(*, limit: int, dry_run: bool, profile_id: int | None) -> dict[str, int]:
    async with async_session_factory() as session:
        query = select(JobProfile)
        if profile_id:
            query = query.where(JobProfile.id == profile_id)
        else:
            query = query.where(JobProfile.portrait_meta.is_(None)).order_by(JobProfile.id)
        profiles = list((await session.execute(query.limit(limit))).scalars())
        ok = failed = skipped = 0
        for profile in profiles:
            if profile.portrait_meta is not None and not profile_id:
                skipped += 1
                continue
            raw_rows = list(
                (
                    await session.execute(
                        select(JobRawData)
                        .where(JobRawData.title == profile.title)
                        .order_by(JobRawData.id.desc())
                        .limit(5)
                    )
                ).scalars()
            )
            if not raw_rows:
                skipped += 1
                continue
            data = {
                "title": profile.title,
                "industry": profile.industry,
                "salary": profile.salary_range,
                "description": _raw_text(raw_rows, "description"),
                "requirements": _raw_text(raw_rows, "requirements"),
            }
            if dry_run:
                logger.info("Dry-run portrait | profile={} | title={}", profile.id, profile.title)
                continue
            portrait = await portrait_builder.ainvoke(
                {"job_data": json.dumps(data, ensure_ascii=False)}
            )
            if not portrait.get("portrait_ok"):
                failed += 1
                logger.warning(
                    "Portrait backfill failed | profile={} | error={}",
                    profile.id,
                    portrait.get("portrait_error"),
                )
                continue
            apply_job_portrait(profile, portrait)
            ok += 1
            if ok % 10 == 0:
                await session.commit()
        if not dry_run:
            await session.commit()
        stats = {"profiles": len(profiles), "ok": ok, "failed": failed, "skipped": skipped}
        logger.info("Portrait backfill | {}", stats)
        return stats


async def main() -> None:
    parser = argparse.ArgumentParser(description="回填空白的采集画像")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--profile-id", type=int)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(
        await backfill(
            limit=max(1, min(args.limit, 500)),
            dry_run=args.dry_run,
            profile_id=args.profile_id,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
