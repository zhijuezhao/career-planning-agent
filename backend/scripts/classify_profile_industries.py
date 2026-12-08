"""按标题/JD 把岗位画像归到行业（2026-12-08，F2 后处理）。

BOSS 采集器的 company_industry 大多为空，导入时统一先落 internet_it。
本脚本用确定性关键词规则把 AI/Agent/算法类岗位改归人工智能，并写
job_profile_industries 多标签；不改用户手工维护的物联网/电子行业。

用法：
    cd backend
    python scripts/classify_profile_industries.py --dry-run
    python scripts/classify_profile_industries.py
"""

from __future__ import annotations

import argparse
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.domain.models.collect import IndustryTaxonomy, JobProfileIndustry
from app.domain.models.job import JobProfile
from app.infrastructure.database import async_session_factory
from loguru import logger
from sqlalchemy import select

AI_KEYWORDS = (
    "人工智能",
    "AI",
    "大模型",
    "LLM",
    "Agent",
    "算法",
    "机器学习",
    "深度学习",
    "数据科学",
    "RAG",
    "多模态",
    "智能体",
)


def is_ai_profile(profile: JobProfile) -> bool:
    parts = [profile.title or "", profile.summary or ""]
    card = profile.aggregate_card or {}
    for key in ("role", "summary"):
        value = card.get(key)
        if isinstance(value, str):
            parts.append(value)
    text = " ".join(parts).lower()
    return any(word.lower() in text for word in AI_KEYWORDS)


async def classify(*, dry_run: bool = False) -> dict[str, int]:
    async with async_session_factory() as session:
        industries = {
            row.code: row.name
            for row in (await session.execute(select(IndustryTaxonomy))).scalars()
        }
        ai_name = industries.get("ai_application")
        internet_name = industries.get("internet_it")
        profiles = list((await session.execute(select(JobProfile))).scalars())
        moved_ai = moved_internet = unchanged = 0
        for profile in profiles:
            if profile.industry not in (None, "", internet_name, ai_name):
                unchanged += 1
                continue
            target = ai_name if ai_name and is_ai_profile(profile) else internet_name
            if not target:
                unchanged += 1
                continue
            if profile.industry != target:
                if not dry_run:
                    profile.industry = target
                if target == ai_name:
                    moved_ai += 1
                else:
                    moved_internet += 1
            else:
                unchanged += 1

            if dry_run or not profile.id:
                continue
            code = "ai_application" if target == ai_name else "internet_it"
            link = (
                await session.execute(
                    select(JobProfileIndustry).where(
                        JobProfileIndustry.job_profile_id == profile.id,
                        JobProfileIndustry.industry_code == code,
                    )
                )
            ).scalar_one_or_none()
            if link is None:
                session.add(
                    JobProfileIndustry(
                        job_profile_id=profile.id,
                        industry_code=code,
                        posting_count=1,
                        share=1,
                    )
                )
        if not dry_run:
            await session.commit()
        stats = {
            "profiles": len(profiles),
            "moved_ai": moved_ai,
            "moved_internet": moved_internet,
            "unchanged": unchanged,
        }
        logger.info("Profile industry classify | {}", stats)
        return stats


async def main() -> None:
    parser = argparse.ArgumentParser(description="按关键词细分岗位行业")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(await classify(dry_run=args.dry_run))


if __name__ == "__main__":
    asyncio.run(main())
