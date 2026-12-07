"""F2 采集落库：staging、行业多标签、用工类型与 raw 扩列。

Revision ID: d4f6b8c0e2a4
Revises: c3e5a7b9d1f4
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d4f6b8c0e2a4"
down_revision = "c3e5a7b9d1f4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── 画像：用工类型进唯一键（决策 A）────────────────────────────────────
    op.add_column(
        "job_profiles",
        sa.Column("employment_type", sa.String(length=20), server_default="全职", nullable=False),
    )
    op.drop_index("uq_job_profiles_title_level", table_name="job_profiles")
    op.create_index(
        "uq_job_profiles_title_level_emp",
        "job_profiles",
        ["title_key", "level", "employment_type"],
        unique=True,
    )

    # ── raw：采集血缘与原始字段 ────────────────────────────────────────────
    op.add_column("job_raw_data", sa.Column("task_id", sa.BigInteger(), nullable=True))
    op.add_column(
        "job_raw_data",
        sa.Column(
            "title_key",
            sa.String(length=200),
            sa.Computed("lower(regexp_replace(btrim(title), '\\s+', ' ', 'g'))", persisted=True),
            nullable=True,
        ),
    )
    op.add_column("job_raw_data", sa.Column("industry_code", sa.String(length=64), nullable=True))
    op.add_column("job_raw_data", sa.Column("collector", sa.String(length=30), nullable=True))
    op.add_column("job_raw_data", sa.Column("source_domain", sa.String(length=200), nullable=True))
    op.add_column("job_raw_data", sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("job_raw_data", sa.Column("salary_min_monthly", sa.Integer(), nullable=True))
    op.add_column("job_raw_data", sa.Column("salary_max_monthly", sa.Integer(), nullable=True))
    op.add_column(
        "job_raw_data",
        sa.Column("employment_type", sa.String(length=20), server_default="全职", nullable=False),
    )
    op.add_column("job_raw_data", sa.Column("quality_grade", sa.String(length=2), nullable=True))
    op.create_foreign_key(
        "fk_job_raw_data_task", "job_raw_data", "agent_tasks", ["task_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_job_raw_active_title", "job_raw_data", ["is_active", "title_key"])
    op.create_index("ix_job_raw_industry", "job_raw_data", ["industry_code", "posted_at"])
    op.create_index("ix_job_raw_task", "job_raw_data", ["task_id"])

    # ── 向量元信息（F4 报告溯源需要，先建列）──────────────────────────────
    op.add_column("job_match_embeddings", sa.Column("model", sa.String(length=100), nullable=True))
    op.add_column("job_match_embeddings", sa.Column("dim", sa.SmallInteger(), nullable=True))
    op.add_column("job_match_embeddings", sa.Column("text_hash", sa.String(length=64), nullable=True))
    op.create_index(
        "uq_job_match_embeddings_profile",
        "job_match_embeddings",
        ["job_profile_id"],
        unique=True,
    )

    # ── 采集暂存 ──────────────────────────────────────────────────────────
    op.create_table(
        "collect_staging",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("task_id", sa.BigInteger(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("source_domain", sa.String(length=200), nullable=True),
        sa.Column("family_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("company", sa.String(length=200), nullable=True),
        sa.Column("city", sa.String(length=50), nullable=True),
        sa.Column("salary", sa.String(length=50), nullable=True),
        sa.Column("salary_min_monthly", sa.Integer(), nullable=True),
        sa.Column("salary_max_monthly", sa.Integer(), nullable=True),
        sa.Column("industry", sa.String(length=100), nullable=True),
        sa.Column("industry_code", sa.String(length=64), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("requirements", sa.Text(), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expire_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("employment_type", sa.String(length=20), server_default="全职", nullable=False),
        sa.Column("raw_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("dedup_key", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="staged", nullable=False),
        sa.Column("reject_code", sa.String(length=50), nullable=True),
        sa.Column("reject_reason", sa.String(length=200), nullable=True),
        sa.Column("quality_grade", sa.String(length=2), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["family_id"], ["job_families.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["task_id"], ["agent_tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id", "source_url"),
    )
    op.create_index("ix_collect_staging_status", "collect_staging", ["task_id", "status"])
    op.create_index("ix_collect_staging_dedup", "collect_staging", ["dedup_key"])

    # ── 画像行业多标签 ────────────────────────────────────────────────────
    op.create_table(
        "job_profile_industries",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("job_profile_id", sa.BigInteger(), nullable=False),
        sa.Column("industry_code", sa.String(length=64), nullable=False),
        sa.Column("posting_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("share", sa.Numeric(precision=5, scale=4), server_default="0", nullable=False),
        sa.Column("salary_p50", sa.Integer(), nullable=True),
        sa.Column("top_cities", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("top_companies", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["industry_code"], ["industry_taxonomy.code"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_profile_id"], ["job_profiles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_profile_id", "industry_code"),
    )
    op.create_index(
        "ix_jpi_industry",
        "job_profile_industries",
        ["industry_code", "posting_count"],
    )


def downgrade() -> None:
    op.drop_index("ix_jpi_industry", table_name="job_profile_industries")
    op.drop_table("job_profile_industries")
    op.drop_index("ix_collect_staging_dedup", table_name="collect_staging")
    op.drop_index("ix_collect_staging_status", table_name="collect_staging")
    op.drop_table("collect_staging")

    op.drop_index("uq_job_match_embeddings_profile", table_name="job_match_embeddings")
    op.drop_column("job_match_embeddings", "text_hash")
    op.drop_column("job_match_embeddings", "dim")
    op.drop_column("job_match_embeddings", "model")

    op.drop_index("ix_job_raw_task", table_name="job_raw_data")
    op.drop_index("ix_job_raw_industry", table_name="job_raw_data")
    op.drop_index("ix_job_raw_active_title", table_name="job_raw_data")
    op.drop_constraint("fk_job_raw_data_task", "job_raw_data", type_="foreignkey")
    op.drop_column("job_raw_data", "quality_grade")
    op.drop_column("job_raw_data", "employment_type")
    op.drop_column("job_raw_data", "salary_max_monthly")
    op.drop_column("job_raw_data", "salary_min_monthly")
    op.drop_column("job_raw_data", "posted_at")
    op.drop_column("job_raw_data", "source_domain")
    op.drop_column("job_raw_data", "collector")
    op.drop_column("job_raw_data", "industry_code")
    op.drop_column("job_raw_data", "title_key")
    op.drop_column("job_raw_data", "task_id")

    op.drop_index("uq_job_profiles_title_level_emp", table_name="job_profiles")
    op.create_index("uq_job_profiles_title_level", "job_profiles", ["title_key", "level"], unique=True)
    op.drop_column("job_profiles", "employment_type")
