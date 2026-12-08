"""自动化调度 API 契约（F2/F3）。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class AutomationScheduleCreate(BaseModel):
    source_key: str = Field(..., max_length=200)
    source_name: str = Field(..., max_length=200)
    source_type: str = Field("shixiseng", max_length=50)
    industry: str | None = Field(None, max_length=100)
    keywords: str = Field("", max_length=300)
    interval_days: float = Field(7, ge=0.1, le=365)
    is_active: bool = True


class AutomationScheduleUpdate(BaseModel):
    source_name: str | None = Field(None, max_length=200)
    source_type: str | None = Field(None, max_length=50)
    industry: str | None = Field(None, max_length=100)
    keywords: str | None = Field(None, max_length=300)
    interval_days: float | None = Field(None, ge=0.1, le=365)
    is_active: bool | None = None


class AutomationScheduleResponse(BaseModel):
    id: int
    source_key: str
    source_name: str
    source_type: str
    industry: str | None = None
    keywords: str | None = None
    interval_days: float
    is_active: bool
    last_run_at: datetime | None = None
    last_item_count: int | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class AutomationScheduleListResponse(BaseModel):
    total: int
    items: list[AutomationScheduleResponse]


class AutomationRunResponse(BaseModel):
    task_id: int
    status: str


__all__ = [
    "AutomationRunResponse",
    "AutomationScheduleCreate",
    "AutomationScheduleListResponse",
    "AutomationScheduleResponse",
    "AutomationScheduleUpdate",
]
