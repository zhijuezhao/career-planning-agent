"""采集暂存 API 契约（F2）。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class StagingResponse(BaseModel):
    id: int
    task_id: int
    source_url: str
    source_domain: str | None = None
    family_id: int | None = None
    title: str | None = None
    company: str | None = None
    city: str | None = None
    salary: str | None = None
    industry: str | None = None
    employment_type: str
    status: str
    reject_code: str | None = None
    reject_reason: str | None = None
    quality_grade: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class StagingListResponse(BaseModel):
    total: int
    counts: dict[str, int] = Field(default_factory=dict)
    items: list[StagingResponse]


class StagingApproveRequest(BaseModel):
    ids: list[int] = Field(default_factory=list)


class StagingApproveResponse(BaseModel):
    accepted: int
    rejected: int
    skipped: int


class StagingRejectRequest(BaseModel):
    ids: list[int] = Field(default_factory=list)
    reason: str = "manual"


__all__ = [
    "StagingApproveRequest",
    "StagingApproveResponse",
    "StagingListResponse",
    "StagingRejectRequest",
    "StagingResponse",
]
