"""快照冻结证据池（C 方案 S11，2026-11-18）

Revision ID: a9c1e3f5b7d2
Revises: e5a7c9d1f3b5

为什么要单独一列
----------------
证据池是"六维分数凭什么"的锚点，必须在**快照冻结**时一起冻住：
1. 之后重解析/换提示词/换量表，历史快照的证据不能跟着变；
2. 匹配报告/前端展开需要按快照读取，而不是回读当前简历（可能已被覆盖）；
3. 旧快照与 `single` 回滚模式没有证据 → 列 `nullable`，读取侧按 `[]` 处理即可，
   **不回填**历史数据（回填只会造假证据）。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a9c1e3f5b7d2"
down_revision = "e5a7c9d1f3b5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "profile_snapshots",
        sa.Column(
            "evidence_pool_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="证据池（冻结）；NULL = 该快照无证据（旧数据/single 模式）",
        ),
    )


def downgrade() -> None:
    op.drop_column("profile_snapshots", "evidence_pool_json")
