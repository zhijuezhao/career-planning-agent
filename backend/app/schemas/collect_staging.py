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


class StagingDetailResponse(StagingResponse):
    """单条样本详情：审核看板要看到岗位全文，光靠列表看不到合规不合规。"""

    industry_code: str | None = None
    description: str | None = None
    requirements: str | None = None
    posted_at: datetime | None = None
    salary_min_monthly: int | None = None
    salary_max_monthly: int | None = None
    raw_payload: dict | None = None


class StagingListResponse(BaseModel):
    total: int
    counts: dict[str, int] = Field(default_factory=dict)
    items: list[StagingResponse] = []


class StagingApproveRequest(BaseModel):
    ids: list[int] = Field(default_factory=list)
    #: 管理端人工审批默认开启；工作流内部要用自动挡时显式传 false。
    manual: bool = True


class StagingApproveResponse(BaseModel):
    accepted: int
    rejected: int
    skipped: int
    flagged: int = 0
    raw_written: int = 0
    profiles: int = 0
    #: 入库后仍不足 5 条的岗位组：`[{"title": "会计", "have": 3, "need": 2}]`
    shortages: list[dict] = Field(default_factory=list)
    #: 缺口自动补采任务 id（手动审批时由后端自动建）
    followup_task_id: int | None = None


class StagingRejectRequest(BaseModel):
    ids: list[int] = Field(default_factory=list)
    reason: str = "manual"


__all__ = [
    "StagingApproveRequest",
    "StagingApproveResponse",
    "StagingDetailResponse",
    "StagingListResponse",
    "StagingRejectRequest",
    "StagingResponse",
]
