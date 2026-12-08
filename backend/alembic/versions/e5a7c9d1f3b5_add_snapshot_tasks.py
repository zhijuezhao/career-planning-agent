"""快照任务落库（2026-10-26 审计 A / 问题 P42 P19）

Revision ID: e5a7c9d1f3b5
Revises: d8f1b2c3e4a5

`POST /profile/snapshot` 是异步任务，但任务状态原先只存在进程内的 `_TASKS` dict：

- 生产 `--workers 4`：POST 落 A 进程、轮询落 B 进程 → **404**，前端报"画像生成失败"；
- 进程重启：任务全丢，用户只能重来；
- 没有 TTL / 清理，内存只增不减。

本迁移建 `snapshot_tasks`：任一 worker 都能回答任务状态，重启后未完成的行仍在
（轮询按超时判 failed，不会无限转圈）。

兼容性
------
新表 + 可空字段，无数据迁移；老代码路径（内存表）删掉即可，不需要回填历史任务。
`task_id` 直接用 `uuid4().hex` 做主键（32 字符），省一个自增列。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e5a7c9d1f3b5"
down_revision = "d8f1b2c3e4a5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "snapshot_tasks",
        sa.Column("task_id", sa.String(length=32), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default="running",
        ),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("snapshot_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_snapshot_tasks_user_id_users", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["profile_snapshots.id"],
            name="fk_snapshot_tasks_snapshot_id_profile_snapshots",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_snapshot_tasks_user_id", "snapshot_tasks", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_snapshot_tasks_user_id", table_name="snapshot_tasks")
    op.drop_table("snapshot_tasks")
