"""Postgres advisory lock：同一份简历的**并发重复解析**互斥（2026-11-17，P52）。

要解决的问题
------------
`/resume/upload` 已有 `content_hash` 去重，但去重是"先查再写"，**查与写之间没有互斥**：
两个并发请求（用户双击、前端超时重试、网关重放）会双双查不到、双双解析、
双倍 LLM 花费，并落两条 `resumes` 行（实测事故的同款形态）。

为什么用 advisory lock 而不是唯一约束
------------------------------------
同一份文件**允许**有多行（失败/空解析后重传要能再解析），所以不能给
`(user_id, content_hash)` 加唯一约束。advisory lock 只表达"此刻有人在解析它"。

为什么必须用**专用连接**
------------------------
`pg_try_advisory_lock` 是**会话级**锁，随连接关闭/显式 unlock 释放。请求里的
`AsyncSession` 在 `commit()` 后会把连接归还连接池，后续语句可能拿到**另一条**连接——
那样 unlock 会打到错误的会话上，锁就泄漏到池里（同文件此后一直 409）。
所以这里单独 `engine.connect()` 拿一条连接、持有到解析结束，再 unlock + close。

连接成本：一次上传会短暂多占 1 条连接（解析时长）。连接池 20+10，正常并发量下无碍；
这比"漏锁导致同文件永久 409"或"锁不住导致双倍花费"都划算。

使用约定
--------
```python
lock = await try_acquire_parse_lock(user_id, content_hash)
if lock is None:
    raise ...  # 409
try:
    ...
finally:
    await release_parse_lock(lock, user_id, content_hash)
```
`release_parse_lock` 必须在 `finally` 里：异常/超时/提前 return 都要解锁。
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


def parse_lock_key(user_id: int, content_hash: str) -> str:
    """锁名：同一用户 + 同一文件内容 → 同一把锁（纯函数，便于单测）。"""
    return f"resume_parse:{user_id}:{content_hash}"


def report_lock_key(user_id: int, snapshot_id: int) -> str:
    """锁名：同一用户 + 同一快照 → 同一把报告生成锁（F3，防重复点/重放）。"""
    return f"report_generate:{user_id}:{snapshot_id}"


def task_lock_key(task_key: str) -> str:
    """锁名：同一 agent_task 同时只允许一个 Runner。"""
    return f"agent_task:{task_key}"


async def _acquire(key: str) -> AsyncConnection | None:
    from app.infrastructure.database import engine

    connection = await engine.connect()
    try:
        acquired = (
            await connection.execute(
                text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"),
                {"key": key},
            )
        ).scalar()
    except Exception:
        await connection.close()
        raise
    if not acquired:
        await connection.close()
        return None
    return connection


async def _release(connection: AsyncConnection, key: str) -> None:
    try:
        await connection.execute(
            text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"),
            {"key": key},
        )
    finally:
        await connection.close()


async def try_acquire_parse_lock(
    user_id: int, content_hash: str
) -> AsyncConnection | None:
    """尝试拿锁：拿到返回**专用连接**（调用方负责 release），被占用返回 None。"""
    return await _acquire(parse_lock_key(user_id, content_hash))


async def release_parse_lock(
    connection: AsyncConnection, user_id: int, content_hash: str
) -> None:
    """解锁并归还连接；锁已不存在（极少见）也不抛，避免盖掉原始错误。"""
    await _release(connection, parse_lock_key(user_id, content_hash))


async def try_acquire_report_lock(
    user_id: int, snapshot_id: int
) -> AsyncConnection | None:
    """报告生成互斥：同一用户 + 同一快照同时只允许一个生成请求（返回 409）。"""
    return await _acquire(report_lock_key(user_id, snapshot_id))


async def release_report_lock(
    connection: AsyncConnection, user_id: int, snapshot_id: int
) -> None:
    await _release(connection, report_lock_key(user_id, snapshot_id))


async def try_acquire_task_lock(task_key: str) -> AsyncConnection | None:
    """agent_task 互斥：4 worker 同时启动同一任务时只有一个拿到连接锁。"""
    return await _acquire(task_lock_key(task_key))


async def release_task_lock(connection: AsyncConnection, task_key: str) -> None:
    await _release(connection, task_lock_key(task_key))


async def try_acquire_key_lock(key: str) -> AsyncConnection | None:
    """通用短锁（调度器等）；拿到返回专用连接，调用方必须 release。"""
    return await _acquire(f"key:{key}")


async def release_key_lock(connection: AsyncConnection, key: str) -> None:
    await _release(connection, f"key:{key}")


__all__ = [
    "parse_lock_key",
    "release_key_lock",
    "release_parse_lock",
    "release_report_lock",
    "release_task_lock",
    "report_lock_key",
    "task_lock_key",
    "try_acquire_key_lock",
    "try_acquire_parse_lock",
    "try_acquire_report_lock",
    "try_acquire_task_lock",
]
