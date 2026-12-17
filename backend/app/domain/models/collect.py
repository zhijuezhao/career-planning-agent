"""行业字典与岗位族模型（F0 先建表，F1 补 CRUD/种子）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base


class IndustryTaxonomy(Base):
    __tablename__ = "industry_taxonomy"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    parent_code: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("industry_taxonomy.code"), nullable=True
    )
    aliases: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    level: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="1")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class JobFamily(Base):
    __tablename__ = "job_families"
    __table_args__ = (
        UniqueConstraint("industry_code", "title_key", name="uq_job_families_industry_title"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    industry_code: Mapped[str] = mapped_column(
        String(64), ForeignKey("industry_taxonomy.code", ondelete="CASCADE"), nullable=False
    )
    # 岗位树（2026-12-16）：1=大类（如「前端开发」），2=细分（如「Web前端」）。
    # 采集只认 level=2 的叶子族；大类只用来归拢和汇总画像，不能直接当采集目标。
    # 存量平铺岗位族默认 level=2、parent_id 为空 → 界面里归到「未归类」。
    level: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="2")
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("job_families.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    title_key: Mapped[str] = mapped_column(String(200), nullable=False)
    aliases: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    source: Mapped[str] = mapped_column(String(20), nullable=False, server_default="llm")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="draft")
    sample_target: Mapped[int] = mapped_column(Integer, nullable=False, server_default="5")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default="100")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CollectStaging(Base):
    """采集样本暂存池：审批后才进 job_raw_data / 画像管线。"""

    __tablename__ = "collect_staging"
    __table_args__ = (
        UniqueConstraint("task_id", "source_url", name="uq_collect_staging_task_url"),
        Index(
            "ix_collect_staging_staged_created",
            "created_at",
            postgresql_where=text("status = 'staged'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("agent_tasks.id", ondelete="CASCADE"), nullable=False
    )
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    source_domain: Mapped[str | None] = mapped_column(String(200))
    family_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("job_families.id", ondelete="SET NULL")
    )
    title: Mapped[str | None] = mapped_column(String(200))
    company: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str | None] = mapped_column(String(50))
    salary: Mapped[str | None] = mapped_column(String(50))
    salary_min_monthly: Mapped[int | None] = mapped_column(Integer)
    salary_max_monthly: Mapped[int | None] = mapped_column(Integer)
    industry: Mapped[str | None] = mapped_column(String(100))
    industry_code: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(Text)
    requirements: Mapped[str | None] = mapped_column(Text)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expire_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    employment_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="全职", server_default="全职"
    )
    raw_payload: Mapped[dict | None] = mapped_column(JSONB)
    dedup_key: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="staged", server_default="staged")
    reject_code: Mapped[str | None] = mapped_column(String(50))
    reject_reason: Mapped[str | None] = mapped_column(String(200))
    quality_grade: Mapped[str | None] = mapped_column(String(2))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JobProfileIndustry(Base):
    """画像的行业多标签（决策 C：行业不进画像唯一键）。"""

    __tablename__ = "job_profile_industries"
    __table_args__ = (
        UniqueConstraint("job_profile_id", "industry_code", name="uq_jpi_profile_industry"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_profile_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("job_profiles.id", ondelete="CASCADE"), nullable=False
    )
    industry_code: Mapped[str] = mapped_column(
        String(64), ForeignKey("industry_taxonomy.code", ondelete="CASCADE"), nullable=False
    )
    posting_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    share: Mapped[float] = mapped_column(Numeric(5, 4), nullable=False, server_default="0")
    salary_p50: Mapped[int | None] = mapped_column(Integer)
    top_cities: Mapped[list | None] = mapped_column(JSONB)
    top_companies: Mapped[list | None] = mapped_column(JSONB)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


__all__ = ["CollectStaging", "IndustryTaxonomy", "JobFamily", "JobProfileIndustry"]
