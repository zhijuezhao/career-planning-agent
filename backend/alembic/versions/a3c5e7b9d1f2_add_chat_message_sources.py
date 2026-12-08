"""add chat_messages.sources（#21 引用溯源）

Revision ID: a3c5e7b9d1f2
Revises: d2e3f4a5b6c7

背景（2026-10-22）
----------------
#21 要在"回答"上留下**结构化依据**：这条回复引用了哪些岗位画像、哪个版本的画像快照、
实际调用过哪些工具。载荷契约见 `app/core/chat/sources.py`。

设计取舍
--------
* **可空列**：老消息没有溯源信息是**正常**的（不是错误），前端/序列化按空数组处理；
  因此不需要回填数据，也不需要 `server_default`。
* JSONB 而不是独立表：来源是"跟着消息走的附属信息"，条数有限（`MAX_SOURCES=50`），
  没有独立查询需求（不像 `report_records` 那样需要被 join）。
* 与 `chat_messages.viz`（C1 可视化）用**同一种存储形态**（JSONB 数组），
  前端与序列化逻辑可以复用。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "a3c5e7b9d1f2"
down_revision = "d2e3f4a5b6c7"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # 幂等：老库可能已由 apply_ddl.py 手工加过这一列
    if "sources" not in _columns("chat_messages"):
        op.add_column("chat_messages", sa.Column("sources", JSONB(), nullable=True))


def downgrade() -> None:
    if "sources" in _columns("chat_messages"):
        op.drop_column("chat_messages", "sources")
