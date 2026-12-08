"""十分制量程切换：画像/快照/匹配明细的版本标记（2026-10-25 Step 12）

Revision ID: c7e9a1b3d5f7
Revises: b4d6f8a0c2e3

背景
----
六维评分从 1–5（5 档整数）升级到 1–10（10 条行为锚点 + 0.1 微调），
设计稿见 `docs/六维评分量表-十分制-设计稿.md`。切换后**新旧量程不能混算**：
旧画像迁移后是 1.5–9.5，新画像是 1–10，匹配公式 `min(user/job, 1.0)` 会把
口径差异当成能力差异（评审 R2）。所以三张表都要能回答"这批分按哪版量表打的"：

1. `job_profiles.portrait_meta`：`{rubric_version, status: ok|fallback,
   importance_hint, portrait_error}` —— 从此不再靠"六维全同分 + summary 空"
   去**猜**哪条是当年超时兜底的默认画像（§20.1 那批"全 3"就是这么猜出来的）。
2. `profile_snapshots.rubric_version`：NULL = 十分制之前的历史快照（旧 1–5 口径）。
3. `job_match_records.rubric_version`：历史行保持 NULL，**不改写**历史结论（评审 R5）。

兼容性
------
三列全部 `nullable`，不加 NOT NULL、不加默认值：
- 旧数据的 NULL 本身就是有意义的信号（"旧口径"），不该被默认值抹平；
- 匹配端严格模式（`MATCHING_STRICT_SCALE=true`，默认）会拒绝 NULL 与当前版本混算，
  并提示用户重建画像 —— 这是**有意的硬约束**，不是兼容性 bug。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c7e9a1b3d5f7"
down_revision = "b4d6f8a0c2e3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "job_profiles",
        sa.Column("portrait_meta", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "profile_snapshots",
        sa.Column("rubric_version", sa.String(length=20), nullable=True),
    )
    op.add_column(
        "job_match_records",
        sa.Column("rubric_version", sa.String(length=20), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("job_match_records", "rubric_version")
    op.drop_column("profile_snapshots", "rubric_version")
    op.drop_column("job_profiles", "portrait_meta")
