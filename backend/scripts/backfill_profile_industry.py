"""用 job_raw_data.industry 回填 job_profiles.industry（P0-1，2026-12-06）。

背景：聚合链路此前读模型卡的 `top_industries`，但提示词从不产出该键，导致新画像
industry 恒为 NULL；本脚本按 `title_key` 关联 raw 行做一次确定性回填。

用法：
    cd backend
    python scripts/backfill_profile_industry.py --dry-run
    python scripts/backfill_profile_industry.py
"""

from __future__ import annotations

import argparse
import asyncio
import pathlib
import sys
from collections import Counter

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from loguru import logger
from sqlalchemy import select

from app.core.dedup_keys import normalise_title
from app.core.job_agent.tools.pre_cleaner import _clean_industry
from app.domain.models.job import JobProfile, JobRawData
from app.infrastructure.database import async_session_factory


async def backfill(*, dry_run: bool = False) -> dict[str, int]:
    async with async_session_factory() as session:
        raw_rows = (await session.execute(select(JobRawData))).scalars().all()
        profiles = (await session.execute(select(JobProfile))).scalars().all()

        mapping: dict[str, Counter[str]] = {}
        for row in raw_rows:
            if not row.title or not row.industry:
                continue
            key = normalise_title(str(row.title))
            value = _clean_industry(str(row.industry)) or str(row.industry).strip()
            if key and value:
                mapping.setdefault(key, Counter())[value] += 1

        updated = 0
        unchanged = 0
        unmatched = 0
        for profile in profiles:
            counter = mapping.get(str(profile.title_key or ""))
            if not counter:
                unmatched += 1
                continue
            dominant = counter.most_common(1)[0][0]
            if profile.industry == dominant:
                unchanged += 1
                continue
            if not dry_run:
                profile.industry = dominant
            updated += 1

        if not dry_run:
            await session.commit()

        stats = {
            "raw_rows": len(raw_rows),
            "profiles": len(profiles),
            "updated": updated,
            "unchanged": unchanged,
            "unmatched": unmatched,
        }
        logger.info("Profile industry backfill | stats={} | dry_run={}", stats, dry_run)
        return stats


async def main() -> None:
    parser = argparse.ArgumentParser(description="用 raw 行的 industry 回填岗位画像")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    stats = await backfill(dry_run=args.dry_run)
    print(stats)


if __name__ == "__main__":
    asyncio.run(main())
