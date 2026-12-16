"""岗位二级树第二步：原始招聘行记录归属的细分岗位族。

- `job_raw_data.family_id`（可空，FK job_families.id ON DELETE SET NULL）
  采集时来自暂存行的 family_id；历史行/关键词采集行为空，聚合时按 名称/别名 兜底归口。

Revision ID: f2c8e4a6b1d9
Revises: e7b9d1f3a5c7
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f2c8e4a6b1d9"
down_revision = "e7b9d1f3a5c7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("job_raw_data", sa.Column("family_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_job_raw_data_family",
        "job_raw_data",
        "job_families",
        ["family_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_job_raw_family", "job_raw_data", ["family_id", "is_active"])


def downgrade() -> None:
    op.drop_index("ix_job_raw_family", table_name="job_raw_data")
    op.drop_constraint("fk_job_raw_data_family", "job_raw_data", type_="foreignkey")
    op.drop_column("job_raw_data", "family_id")