"""career_knowledge 增加中文检索文本与 tsvector 生成列（#19 混合检索）

Revision ID: b4d6f8a0c2e3
Revises: a3c5e7b9d1f2

背景（2026-10-22）
----------------
#19 要做"向量 + 关键词"混合检索。原方案直接用
``to_tsvector('simple', title || ' ' || content)`` —— **对中文无效**：
PostgreSQL 的 ``simple`` 配置不做中文分词，一整句中文会变成**一个 lexeme**，
关键词召回恒为 0。

改为：
1. ``search_text TEXT``：应用侧 ``jieba`` 分词后用空格连接（见 `app/core/rag/text.py`）；
2. ``tsv TSVECTOR`` 为 **STORED 生成列**：``to_tsvector('simple', coalesce(search_text,''))``，
   数据库负责保持一致，应用永远不会写歪；
3. GIN 索引 ``ix_career_knowledge_tsv`` 支撑 ``@@`` 查询。

为什么不用生成列直接做中文分词：PG 侧没有中文分词器（zhparser/pg_bigm 都不在
`pgvector/pgvector:pg17` 镜像里，CI 也不会装），所以分词必须在应用侧完成。

兼容性
------
* 老数据 ``search_text`` 为 NULL → ``tsv`` 为空 → 关键词路返回空，
  混合检索**自动退化为纯向量**（不报错）。回填脚本：`scripts/backfill_knowledge_search_text.py`。
* 列与索引都不影响既有纯向量检索路径。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b4d6f8a0c2e3"
down_revision = "a3c5e7b9d1f2"
branch_labels = None
depends_on = None

#: 生成列表达式：**必须**用两参数版本（带 regconfig）—— `to_tsvector(text)` 是 STABLE，
#: 不能用于生成列；`to_tsvector('simple', text)` 是 IMMUTABLE，才被 PostgreSQL 接受。
TSV_EXPR = "to_tsvector('simple', coalesce(search_text, ''))"

INDEX_NAME = "ix_career_knowledge_tsv"


def _columns(table: str) -> set[str]:
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    columns = _columns("career_knowledge")

    if "search_text" not in columns:
        op.add_column("career_knowledge", sa.Column("search_text", sa.Text(), nullable=True))

    if "tsv" not in columns:
        op.add_column(
            "career_knowledge",
            sa.Column(
                "tsv",
                postgresql.TSVECTOR(),
                sa.Computed(TSV_EXPR, persisted=True),
                nullable=True,
            ),
        )

    op.execute(f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON career_knowledge USING gin (tsv)")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX_NAME}")
    if "tsv" in _columns("career_knowledge"):
        op.drop_column("career_knowledge", "tsv")
    if "search_text" in _columns("career_knowledge"):
        op.drop_column("career_knowledge", "search_text")
