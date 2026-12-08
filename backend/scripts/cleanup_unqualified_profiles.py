"""清理不合格岗位画像（2026-12-08）。

规则：
- `portrait_meta IS NULL`（采集快捷落库导致空画像）→ 删除 profile；
- 可选 `--min-postings N`：删除聚合岗位数 < N 的 profile（默认不启用，避免误删旧数据）。

只删 profile 及其从属行；保留 job_raw_data，供新管线重新聚合。

用法：
    python scripts/cleanup_unqualified_profiles.py --dry-run
    python scripts/cleanup_unqualified_profiles.py --dry-run --min-postings 10
    python scripts/cleanup_unqualified_profiles.py
"""

from __future__ import annotations

import argparse
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.domain.models.collect import JobProfileIndustry
from app.domain.models.job import JobProfile
from app.domain.models.job_company_link import JobCompanyLink
from app.domain.models.vector import JobMatchEmbedding
from app.infrastructure.database import async_session_factory
from loguru import logger
from sqlalchemy import delete, select


def _posting_count(profile: JobProfile) -> int:
    card = profile.aggregate_card or {}
    try:
        return int(card.get("posting_count") or 0)
    except (TypeError, ValueError):
        return 0


async def cleanup(*, dry_run: bool, min_postings: int | None) -> dict[str, int]:
    async with async_session_factory() as session:
        profiles = list((await session.execute(select(JobProfile))).scalars())
        targets: list[JobProfile] = []
        for profile in profiles:
            if profile.portrait_meta is None:
                targets.append(profile)
            elif min_postings is not None and _posting_count(profile) < min_postings:
                targets.append(profile)
        ids = [profile.id for profile in targets]
        logger.info(
            "Unqualified profiles | total={} | targets={} | min_postings={} | dry_run={}",
            len(profiles),
            len(ids),
            min_postings,
            dry_run,
        )
        if not dry_run and ids:
            await session.execute(
                delete(JobCompanyLink).where(JobCompanyLink.job_profile_id.in_(ids))
            )
            await session.execute(
                delete(JobProfileIndustry).where(JobProfileIndustry.job_profile_id.in_(ids))
            )
            await session.execute(
                delete(JobMatchEmbedding).where(JobMatchEmbedding.job_profile_id.in_(ids))
            )
            await session.execute(delete(JobProfile).where(JobProfile.id.in_(ids)))
            await session.commit()
        return {"total": len(profiles), "targets": len(ids), "deleted": 0 if dry_run else len(ids)}


async def main() -> None:
    parser = argparse.ArgumentParser(description="清理不合格岗位画像")
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--apply", action="store_true", help="真正删除；默认只预览")
    parser.add_argument("--min-postings", type=int)
    args = parser.parse_args()
    dry_run = not args.apply
    print(
        await cleanup(
            dry_run=dry_run,
            min_postings=args.min_postings,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
