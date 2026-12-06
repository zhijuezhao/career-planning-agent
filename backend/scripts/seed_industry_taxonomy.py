"""行业字典种子（F1）：4 个行业，幂等 upsert。"""

from __future__ import annotations

import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from loguru import logger
from sqlalchemy import select

from app.domain.models.collect import IndustryTaxonomy
from app.infrastructure.database import async_session_factory

INDUSTRIES = [
    {
        "code": "internet_it",
        "name": "互联网/IT",
        "aliases": ["互联网", "计算机软件", "电子商务", "互联网/游戏/软件", "IT服务"],
        "level": 1,
    },
    {
        "code": "ai_application",
        "name": "人工智能",
        "aliases": ["AI", "大模型", "AIGC", "人工智能应用", "机器学习"],
        "level": 1,
    },
    {
        "code": "iot",
        "name": "物联网",
        "aliases": ["IoT", "智能硬件", "嵌入式"],
        "level": 1,
    },
    {
        "code": "electronics",
        "name": "电子/半导体",
        "aliases": ["半导体", "电子技术", "芯片"],
        "level": 1,
    },
]


async def seed() -> dict[str, int]:
    async with async_session_factory() as session:
        created = updated = 0
        for item in INDUSTRIES:
            row = (
                await session.execute(
                    select(IndustryTaxonomy).where(IndustryTaxonomy.code == item["code"])
                )
            ).scalar_one_or_none()
            if row is None:
                session.add(IndustryTaxonomy(**item, is_active=True))
                created += 1
            else:
                row.name = item["name"]
                row.aliases = item["aliases"]
                row.level = item["level"]
                row.is_active = True
                updated += 1
        await session.commit()
        stats = {"created": created, "updated": updated}
        logger.info("Industry taxonomy seeded | {}", stats)
        return stats


if __name__ == "__main__":
    print(asyncio.run(seed()))
