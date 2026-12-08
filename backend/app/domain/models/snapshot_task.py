"""快照异步任务的**落库**任务表（2026-10-26 审计 A）。

为什么不能用进程内存表
----------------------
原先任务状态放在 `api/v1/snapshot_task.py::_TASKS`（一个模块级 dict）：
- 生产 `uvicorn --workers 4` / 多副本时，POST 落在 A 进程、轮询落到 B 进程 → 404，
  前端显示"画像生成失败"（实测问题 P42/P19）；
- 进程重启（发布、OOM、滚动更新）任务全丢，用户只能重新点一次；
- 内存只增不减，没有 TTL。

落库后：任一 worker 都能回答"任务到哪一步了"；重启后未完成的行仍在，
轮询按 `SNAPSHOT_TASK_TIMEOUT_SECONDS` 判超时转 `failed`，前端不会无限转圈。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base


class SnapshotTask(Base):
    __tablename__ = "snapshot_tasks"

    #: `uuid4().hex`（32 字符）—— 前端拿它轮询
    task_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: running | done | failed
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="running", server_default="running"
    )
    #: 失败原因（截断后入库，避免把整段堆栈写进库）
    message: Mapped[str | None] = mapped_column(Text)
    #: 成功时指向新建/复用的快照
    snapshot_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("profile_snapshots.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
