"""任务取消标记（F0 补充，S5.1）。

**为什么需要这个模块**：采集跑在 `asyncio.to_thread` 里 —— 线程不能被 `task.cancel()`
打断，所以"取消"如果只改数据库状态，实际执行会继续跑到底（S5 验收真机复现：
任务 #86 点了取消，13 分钟后仍写入 15 条暂存并把状态改回 `awaiting_review`）。

做法：取消 = 置一个**线程安全的内存标记**；采集线程在每个翻页/详情之前检查，
一旦发现被取消就抛 `TaskCancelled`，由执行器收尾成 `cancelled`。
任务结束后标记清掉，避免 task_id 复用（不同库里 id 相同）时误伤。
"""

from __future__ import annotations

import threading

_LOCK = threading.Lock()
_CANCELLED: set[int] = set()


class TaskCancelled(RuntimeError):
    """任务被用户取消：不是故障，但必须立刻停止并保持 cancelled 状态。"""


def request_cancel(task_id: int) -> None:
    with _LOCK:
        _CANCELLED.add(int(task_id))


def is_cancelled(task_id: int | None) -> bool:
    if task_id is None:
        return False
    with _LOCK:
        return int(task_id) in _CANCELLED


def clear_cancel(task_id: int | None) -> None:
    if task_id is None:
        return
    with _LOCK:
        _CANCELLED.discard(int(task_id))


def ensure_running(task_id: int | None, where: str = "") -> None:
    """在关键节点调用：被取消就立刻抛，避免继续写库/翻页。"""
    if is_cancelled(task_id):
        detail = f"（{where}）" if where else ""
        raise TaskCancelled(f"任务 #{task_id} 已被取消{detail}")


__all__ = [
    "TaskCancelled",
    "clear_cancel",
    "ensure_running",
    "is_cancelled",
    "request_cancel",
]
