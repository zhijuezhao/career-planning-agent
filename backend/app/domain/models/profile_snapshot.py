from __future__ import annotations

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database import Base


class ProfileSnapshot(Base):
    __tablename__ = "profile_snapshots"
    __table_args__ = (UniqueConstraint("user_id", "serial_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    profile_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("student_profiles.user_id", ondelete="CASCADE"))
    form_raw_json: Mapped[dict] = mapped_column(JSONB, comment="快照时的完整 resume_form")
    five_layers_json: Mapped[dict] = mapped_column(JSONB, comment="五层画像，冻结于快照")
    six_dim_scores_json: Mapped[dict] = mapped_column(JSONB, comment="六维分数，冻结于快照")
    #: 证据池（C 方案，2026-11-18）：随快照冻结，用于"这个分凭什么"的可溯源展示。
    #: 旧快照 / single 模式为 NULL；读取侧一律按 `[]` 处理。
    evidence_pool_json: Mapped[list | None] = mapped_column(
        JSONB, nullable=True, comment="证据池（冻结）；NULL = 该快照无证据（旧数据/single 模式）"
    )
    #: 该快照按哪一版评分量表打分（2026-10-25 十分制）。
    #: NULL = 十分制之前的历史快照（旧 1–5 口径），匹配端严格模式据此拒绝混算。
    rubric_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(1024), comment="画像向量，冻结于快照")
    serial_no: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    description: Mapped[str] = mapped_column(String(255), default="")
    matched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment=(
            "匹配完成标记：NULL=尚未匹配，非空=匹配已完成"
            "（决策 #2，替代 description='matched' 字符串约定）"
        ),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
