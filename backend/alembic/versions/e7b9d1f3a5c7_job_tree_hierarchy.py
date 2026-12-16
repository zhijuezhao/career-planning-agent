"""岗位二级树：岗位族加父子层级，画像加归属/节点类型（2026-12-16）。

- `job_families.parent_id` + `job_families.level`（1=大类，2=细分；存量默认 2）
- `job_profiles.family_id` / `parent_id` / `node_type`（category | specialty）

Revision ID: e7b9d1f3a5c7
Revises: d4f6b8c0e2a4
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e7b9d1f3a5c7"
down_revision = "d4f6b8c0e2a4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "job_families",
        sa.Column("level", sa.SmallInteger(), server_default="2", nullable=False),
    )
    op.add_column("job_families", sa.Column("parent_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_job_families_parent",
        "job_families",
        "job_families",
        ["parent_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_job_families_parent", "job_families", ["industry_code", "parent_id"])

    op.add_column("job_profiles", sa.Column("family_id", sa.BigInteger(), nullable=True))
    op.add_column("job_profiles", sa.Column("parent_id", sa.BigInteger(), nullable=True))
    op.add_column(
        "job_profiles",
        sa.Column("node_type", sa.String(length=20), server_default="specialty", nullable=False),
    )
    op.create_foreign_key(
        "fk_job_profiles_family",
        "job_profiles",
        "job_families",
        ["family_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_job_profiles_parent",
        "job_profiles",
        "job_profiles",
        ["parent_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_job_profiles_family", "job_profiles", ["family_id"])
    op.create_index("ix_job_profiles_parent", "job_profiles", ["parent_id"])


def downgrade() -> None:
    op.drop_index("ix_job_profiles_parent", table_name="job_profiles")
    op.drop_index("ix_job_profiles_family", table_name="job_profiles")
    op.drop_constraint("fk_job_profiles_parent", "job_profiles", type_="foreignkey")
    op.drop_constraint("fk_job_profiles_family", "job_profiles", type_="foreignkey")
    op.drop_column("job_profiles", "node_type")
    op.drop_column("job_profiles", "parent_id")
    op.drop_column("job_profiles", "family_id")

    op.drop_index("ix_job_families_parent", table_name="job_families")
    op.drop_constraint("fk_job_families_parent", "job_families", type_="foreignkey")
    op.drop_column("job_families", "parent_id")
    op.drop_column("job_families", "level")