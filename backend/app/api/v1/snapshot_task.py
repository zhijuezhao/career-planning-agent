"""快照异步任务的**调度**（状态存 `snapshot_tasks` 表，见 snapshot_task_service）。

2026-10-26 审计 A 之前，这里是一张进程内内存 dict（`_TASKS`）：
`--workers 4` 时 POST 与轮询落在不同进程 → 轮询 404；重启任务全丢。
现在只保留"起一个后台任务 + 把结果写回库"这两件事，状态全部由 DB 承载。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from app.domain.services.snapshot_task_service import mark_done, mark_failed

logger = logging.getLogger(__name__)


def start_snapshot_task(
    task_id: str,
    snapshot_factory: Callable[[], Awaitable[Any]],
) -> None:
    """在事件循环里起快照任务；结果（成功/失败）写回 `snapshot_tasks`。

    `task_id` 与库里那行任务**同源**（调用方先 `create_task()` 落库再调这里），
    所以后台任务不需要也不应该自己生成 id —— 否则轮询永远读不到这一行。
    """
    try:
        coro = snapshot_factory()
    except Exception as exc:  # 同步阶段就炸（如参数错）：库里如实记失败
        logger.exception("snapshot task %s registration failed", task_id)
        asyncio.ensure_future(mark_failed(task_id, f"任务启动失败：{exc}"))
        return
    asyncio.ensure_future(_run(task_id, coro))


async def _run(task_id: str, coro: Awaitable[Any]) -> None:
    try:
        snap = await coro
    except asyncio.CancelledError:
        # 进程退出/连接关闭导致任务被取消：别让前端一直看 running
        logger.warning("snapshot task %s cancelled", task_id)
        await mark_failed(task_id, "任务被中断（服务重启或请求关闭），请重试")
        raise
    except Exception as exc:  # noqa: BLE001 - 任何失败都要落库，否则轮询永远 running
        logger.exception("snapshot task %s failed", task_id)
        await mark_failed(task_id, str(exc))
        return
    await mark_done(task_id, snap.id)


__all__ = ["start_snapshot_task"]
