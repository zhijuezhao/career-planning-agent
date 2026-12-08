#!/usr/bin/env python
"""回填 `career_knowledge.search_text`（#19 混合检索，2026-10-22）。

## 为什么要单独一个脚本

`search_text` 由**应用侧** jieba 分词写入；老数据（本列上线前入库的）是 NULL，
对应生成列 `tsv` 为空，关键词路召回为 0（混合检索会静默退化为纯向量）。
本脚本把已有行补齐，**幂等**：只处理 `search_text IS NULL OR search_text = ''` 的行，
重复执行不会重复计算（要全量重算用 `--force`）。

## 用法

    # 预览（不改库）
    python -m scripts.backfill_knowledge_search_text --dry-run

    # 真正回填
    python -m scripts.backfill_knowledge_search_text

    # 全量重算（分词规则改了之后）
    python -m scripts.backfill_knowledge_search_text --force
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.rag.text import build_search_text  # noqa: E402
from app.domain.models.vector import CareerKnowledge  # noqa: E402
from app.infrastructure.database import async_session_factory  # noqa: E402
from loguru import logger  # noqa: E402
from sqlalchemy import or_, select  # noqa: E402

#: 每批处理多少行（顺带控制事务大小与内存）
BATCH_SIZE = 200


async def backfill(*, force: bool = False, dry_run: bool = False) -> dict[str, int]:
    """回填入口。返回 ``{"scanned": n, "updated": n, "empty": n}``。"""
    scanned = updated = empty = 0

    async with async_session_factory() as session:
        stmt = select(CareerKnowledge).order_by(CareerKnowledge.id)
        if not force:
            stmt = stmt.where(
                or_(
                    CareerKnowledge.search_text.is_(None),
                    CareerKnowledge.search_text == "",
                )
            )
        rows = (await session.execute(stmt)).scalars().all()
        logger.info("待处理知识条目 | rows={} | force={} | dry_run={}", len(rows), force, dry_run)

        for index, row in enumerate(rows, start=1):
            scanned += 1
            search_text = build_search_text(row.title, row.content)
            if not search_text:
                # 分词后一个有效 token 都没有（纯标点/空内容）—— 如实跳过并计数
                empty += 1
                logger.warning("分词后无有效 token，跳过 | id={} | title={!r}", row.id, row.title)
                continue

            if dry_run:
                if index <= 3:  # 预演时给前几条样例，便于人工确认分词质量
                    logger.info("样例 | id={} | title={!r} | search_text={!r}", row.id, row.title, search_text[:120])
                updated += 1
                continue

            row.search_text = search_text
            updated += 1

            if index % BATCH_SIZE == 0:
                await session.commit()
                logger.info("已提交一批 | processed={}/{}", index, len(rows))

        if not dry_run:
            await session.commit()

    logger.info(
        "回填完成 | scanned={} | updated={} | empty={} | dry_run={}", scanned, updated, empty, dry_run
    )
    return {"scanned": scanned, "updated": updated, "empty": empty}


def main() -> int:
    parser = argparse.ArgumentParser(description="回填 career_knowledge.search_text（中文分词）")
    parser.add_argument("--force", action="store_true", help="全量重算（默认只补空值）")
    parser.add_argument("--dry-run", action="store_true", help="只预览，不写库")
    args = parser.parse_args()

    stats = asyncio.run(backfill(force=args.force, dry_run=args.dry_run))
    print(stats)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
