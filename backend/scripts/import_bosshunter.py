"""把 BossHunter 的待审岗位导入我们的 collect_staging（F2 sidecar）。

为什么单独跑在宿主机：
BossHunter 的 Agent API 只接受 loopback 对端；Docker 里的 backend 访问
`host.docker.internal:8686` 会被它 403。因此这个脚本在宿主机运行，读
BossHunter → 写开发库；数据仍然走 collect_staging 审批，不直接写画像。

用法（backend 目录）：
    python scripts/import_bosshunter.py --limit 50 --dry-run
    python scripts/import_bosshunter.py --limit 50
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import pathlib
import sqlite3
import sys
from datetime import datetime, timezone
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import httpx
from app.config import get_settings
from app.core.job_agent.collect.gates import is_computer_title, screen
from app.core.job_agent.collect.salary import parse_salary
from app.core.job_agent.collect.types import RawJobRow
from app.domain.models.collect import CollectStaging, IndustryTaxonomy
from app.domain.services import agent_task_service
from app.infrastructure.database import async_session_factory
from loguru import logger
from sqlalchemy import select

BOSSHUNTER_URL = "http://127.0.0.1:8686"
DEFAULT_DB = pathlib.Path(r"D:\code\BossHunter\data\bosshunter.db")
SOURCE_DOMAIN = "www.zhipin.com"


def _clean(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def _employment_type(item: dict) -> str:
    title = str(item.get("title") or "")
    if "实习" in title or "intern" in title.lower() or item.get("recruitment_type") == "intern":
        return "实习"
    return "全职"


def map_item(item: dict, *, industry: str | None, industry_code: str) -> RawJobRow:
    """BossHunter pending item → 我们的 RawJobRow（纯函数，便于测试）。"""
    title = _clean(item.get("title")) or ""
    salary = _clean(item.get("salary"))
    low, high = parse_salary(salary)
    jd = _clean(item.get("jd")) or ""
    experience = _clean(item.get("experience"))
    education = _clean(item.get("education"))
    requirements = "；".join(
        part
        for part in (
            f"经验：{experience}" if experience else "",
            f"学历：{education}" if education else "",
        )
        if part
    )
    job_id = str(item.get("id") or item.get("source_job_id") or "")
    url = _clean(item.get("url")) or (
        f"https://www.zhipin.com/job_detail/{job_id}.html" if job_id else BOSSHUNTER_URL
    )
    return RawJobRow(
        title=title[:200],
        source_url=url,
        source_domain=SOURCE_DOMAIN,
        company=_clean(item.get("company")),
        city=_clean(item.get("city")),
        salary=salary,
        salary_min_monthly=low,
        salary_max_monthly=high,
        industry=industry,
        industry_code=industry_code,
        description=jd,
        requirements=requirements or None,
        employment_type=_employment_type(item),
        raw_payload={
            "adapter": "bosshunter",
            "boss_id": job_id,
            "hr_name": item.get("hr_name"),
            "hr_title": item.get("hr_title"),
            "hr_active": item.get("hr_active"),
            "company_size": item.get("company_size"),
            "company_industry": item.get("company_industry"),
            "recruitment_type": item.get("recruitment_type"),
            "source_keyword": item.get("source_keyword"),
            "source_city_code": item.get("source_city_code"),
            "experience": experience,
            "education": education,
            "jd_truncated": item.get("jd_truncated"),
        },
    )


async def import_pending(
    *, limit: int, industry_code: str, dry_run: bool, db_path: pathlib.Path
) -> dict[str, int]:
    settings = get_settings()
    items: list[dict] = []
    if db_path.exists():
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE status = 'pending' AND deleted_at IS NULL "
                "ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            items = [dict(row) for row in rows]
        finally:
            conn.close()
        logger.info("BossHunter DB read | db={} | items={}", db_path, len(items))
    else:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{BOSSHUNTER_URL}/api/agent/evaluations/pending",
                params={"limit": min(limit, 10)},
            )
            resp.raise_for_status()
            items = (resp.json().get("items") or [])
        logger.info("BossHunter API read | items={}", len(items))
    if dry_run:
        logger.info("BossHunter dry-run | items={}", len(items))
        return {"items": len(items), "staged": 0, "rejected": 0, "created": 0}

    allowed = {d.strip().lower() for d in settings.collect_domain_allowlist.split(",") if d.strip()}
    async with async_session_factory() as session:
        industry = (
            await session.execute(
                select(IndustryTaxonomy).where(IndustryTaxonomy.code == industry_code)
            )
        ).scalar_one_or_none()
        if industry is None:
            raise ValueError(f"行业不存在: {industry_code}")

        task = await agent_task_service.create_task(
            session,
            task_type="job_collect",
            adapter="bosshunter",
            industry_code=industry_code,
            input_data={"source": "bosshunter", "limit": limit},
        )
        await session.flush()
        existing_urls = set(
            (await session.execute(select(CollectStaging.source_url))).scalars()
        )

        staged = rejected = skipped = 0
        for item in items:
            row = map_item(item, industry=industry.name, industry_code=industry_code)
            if row.source_url in existing_urls:
                skipped += 1
                continue
            if not is_computer_title(row.title):
                ok, code, reason = False, "not_computer_role", f"非计算机岗位: {row.title[:40]}"
            else:
                ok, code, reason = screen(row, allowed)
            dedup = hashlib.sha256(f"{row.source_url}|{row.title}".encode()).hexdigest()[:64]
            session.add(
                CollectStaging(
                    task_id=task.id,
                    source_url=row.source_url,
                    source_domain=row.source_domain,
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
                    employment_type=row.employment_type,
                    raw_payload=row.raw_payload,
                    dedup_key=dedup,
                    status="staged" if ok else "rejected",
                    reject_code=code,
                    reject_reason=reason,
                    quality_grade="B" if ok else None,
                )
            )
            if ok:
                staged += 1
            else:
                rejected += 1
            existing_urls.add(row.source_url)

        task.status = "awaiting_review"
        task.progress = 100
        task.finished_at = datetime.now(timezone.utc)
        task.stats = {
            "adapter": "bosshunter",
            "items": len(items),
            "staged": staged,
            "rejected": rejected,
            "skipped": skipped,
        }
        task.summary_json = {
            "headline": f"BossHunter 采集导入：{staged} 条待审，{rejected} 条拒绝，{skipped} 条重复",
            "bullets": [f"来自 BossHunter pending，共 {len(items)} 条"],
            "actions": ["到任务中心/采集暂存审批"],
            "warnings": [],
            "metrics": task.stats,
        }
        task.summary_text = task.summary_json["headline"]
        await session.commit()
        logger.info(
            "BossHunter imported | task={} | staged={} rejected={} skipped={}",
            task.id,
            staged,
            rejected,
            skipped,
        )
        return {
            "items": len(items),
            "staged": staged,
            "rejected": rejected,
            "skipped": skipped,
            "created": task.id,
        }


async def main() -> None:
    parser = argparse.ArgumentParser(description="导入 BossHunter pending 岗位到 collect_staging")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--industry-code", default="internet_it")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    stats = await import_pending(
        limit=max(1, min(args.limit, 200)),
        industry_code=args.industry_code,
        dry_run=args.dry_run,
        db_path=pathlib.Path(args.db),
    )
    print(stats)


if __name__ == "__main__":
    asyncio.run(main())
