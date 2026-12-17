"""面试/对话与简历/待审队列补索引（2026-12-17 巡检）。

- `chat_sessions (user_id, updated_at)`：会话列表按用户过滤 + 最近更新排序；
- `chat_messages (session_id, created_at)`：打开会话按时间正序读消息；
- `resumes (user_id, content_hash, status)`：上传判重 + 用户简历查询；
- `collect_staging (created_at) WHERE status='staged'`：待审队列只扫待审样本。

Revision ID: d4a7c2e9f1b3
Revises: f2c8e4a6b1d9
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d4a7c2e9f1b3"
down_revision = "f2c8e4a6b1d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_chat_sessions_user_updated",
        "chat_sessions",
        ["user_id", "updated_at"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_chat_messages_session_created",
        "chat_messages",
        ["session_id", "created_at"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_resumes_user_hash_status",
        "resumes",
        ["user_id", "content_hash", "status"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_collect_staging_staged_created",
        "collect_staging",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'staged'"),
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_collect_staging_staged_created", table_name="collect_staging", if_exists=True)
    op.drop_index("ix_resumes_user_hash_status", table_name="resumes", if_exists=True)
    op.drop_index("ix_chat_messages_session_created", table_name="chat_messages", if_exists=True)
    op.drop_index("ix_chat_sessions_user_updated", table_name="chat_sessions", if_exists=True)
