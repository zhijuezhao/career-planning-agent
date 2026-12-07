from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, Computed, DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base

#: 关键词检索的生成列表达式（必须与迁移 `b4d6f8a0c2e3` 里的一字不差）。
#: 用两参数版本：`to_tsvector(text)` 是 STABLE，不能做生成列；
#: `to_tsvector('simple', text)` 是 IMMUTABLE，PostgreSQL 才接受。
TSV_EXPR = "to_tsvector('simple', coalesce(search_text, ''))"


class JobMatchEmbedding(Base):
    __tablename__ = "job_match_embeddings"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_profile_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("job_profiles.id"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding = mapped_column(Vector(1024))
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSONB)
    #: F2：向量来源与校验信息（F4 报告证据溯源需要）
    model: Mapped[str | None] = mapped_column(String(100))
    dim: Mapped[int | None] = mapped_column(BigInteger)
    text_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CareerKnowledge(Base):
    __tablename__ = "career_knowledge"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str | None] = mapped_column(String(50))
    embedding = mapped_column(Vector(1024))
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSONB)
    # 中文检索文本（#19，2026-10-22）：`jieba` 分词后用空格连接，供 `tsv` 生成列使用。
    # 为什么不在库里直接 `to_tsvector('simple', title || content)`：`simple` 配置不分词，
    # 中文整句会变成一个 lexeme → 关键词召回恒为 0。详见 `app/core/rag/text.py`。
    # ⚠️ 由**应用侧**写入（`indexer` / 回填脚本）；未回填的老数据为空 → 关键词路退化为空。
    search_text: Mapped[str | None] = mapped_column(Text)
    # STORED 生成列（由数据库维护，ORM 不会写它）。GIN 索引见迁移 `b4d6f8a0c2e3`。
    tsv = mapped_column(TSVECTOR, Computed(TSV_EXPR, persisted=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
