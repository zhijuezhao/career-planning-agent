"""career_knowledge.title 唯一约束

Revision ID: b2d4f6a8c1e3
Revises: a9c1e3f5b7d2
Create Date: 2026-12-05

P2-3：索引器此前是"查—判—插"，并发导入可能重复；给 title 加唯一索引，
写入侧配合 ON CONFLICT DO NOTHING。
"""

from __future__ import annotations

from alembic import op

revision = "b2d4f6a8c1e3"
down_revision = "a9c1e3f5b7d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_career_knowledge_title",
        "career_knowledge",
        ["title"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_career_knowledge_title", table_name="career_knowledge")
