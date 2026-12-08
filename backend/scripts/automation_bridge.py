"""宿主机 BossHunter 自动化桥接（可选 sidecar 入口）。

BossHunter 的 Agent API 只接受 loopback，Docker 内 backend 无法直接调用。
这个脚本在宿主机运行，按 `job_update_schedules` 的到期配置触发 BossHunter
collect，然后把结果导入 `collect_staging` 并交给统一管线/聚合。

启动方式由项目的一键启动脚本负责；不建议手工长期跑。
"""

from __future__ import annotations

import argparse
import asyncio
import pathlib
import sys
from datetime import datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import httpx
from app.domain.models.collect import CollectStaging
from app.domain.models.scheduler import JobUpdateSchedule
from app.domain.services import collect_service
from app.infrastructure.database import async_session_factory
from loguru import logger
from scripts.import_bosshunter import BOSSHUNTER_URL, import_pending
from sqlalchemy import select

POLL_SECONDS = 60


async def _wait_bosshunter(timeout_s: int = 900) -> bool:
    deadline = asyncio.get_event_loop().time() + timeout_s
    while asyncio.get_event_loop().time() < deadline:
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                state = (await client.get(f"{BOSSHUNTER_URL}/api/agent/state")).json()
            task = state.get("task") or {}
            if task.get("status") in (None, "completed", "failed", "cancelled", "stopped"):
                return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("BossHunter state failed | {}", exc)
        await asyncio.sleep(10)
    return False


async def run_once() -> int:
    async with async_session_factory() as session:
        now = datetime.now(timezone.utc)
        rows = list(
            (
                await session.execute(
                    select(JobUpdateSchedule).where(
                        JobUpdateSchedule.is_active.is_(True),
                        JobUpdateSchedule.source_type == "bosshunter",
                    )
                )
            ).scalars()
        )
        due = [
            row
            for row in rows
            if row.last_run_at is None
            or (now - row.last_run_at).total_seconds() >= row.interval_days * 86400
        ]
        if not due:
            return 0
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    f"{BOSSHUNTER_URL}/api/agent/tasks",
                    json={"mode": "collect", "confirm": True},
                )
                resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            logger.warning("BossHunter trigger failed | {}", exc)
            return 0
        await _wait_bosshunter()
        stats = await import_pending(
            limit=200,
            industry_code=due[0].industry or "internet_it",
            dry_run=False,
            db_path=pathlib.Path(r"D:\code\BossHunter\data\bosshunter.db"),
        )
        for row in due:
            row.last_run_at = now
        await session.commit()
        task_id = stats.get("created")
        if task_id:
            async with async_session_factory() as pipeline_session:
                staged = list(
                    (
                        await pipeline_session.execute(
                            select(CollectStaging).where(
                                CollectStaging.task_id == task_id,
                                CollectStaging.status == "staged",
                            )
                        )
                    ).scalars()
                )
                await collect_service.approve_staging(pipeline_session, [row.id for row in staged], source="collect")
                await pipeline_session.commit()
        return 1


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.once:
        print(await run_once())
        return
    while True:
        try:
            await run_once()
        except Exception as exc:  # noqa: BLE001
            logger.warning("BossHunter bridge tick failed | {}", exc)
        await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
