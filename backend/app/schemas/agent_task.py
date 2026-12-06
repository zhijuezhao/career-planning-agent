"""Agent 任务 API 的 Pydantic 契约（F0）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AgentTaskCreate(BaseModel):
    task_type: str = Field(..., min_length=1, max_length=30)
    task_key: str | None = Field(None, max_length=64)
    industry_code: str | None = Field(None, max_length=64)
    adapter: str | None = Field(None, max_length=30)
    input: dict[str, Any] = Field(default_factory=dict)


class AgentTaskStepResponse(BaseModel):
    id: int
    step_key: str
    step_name: str
    attempt: int
    status: str
    stats: dict[str, Any] | None = None
    message: str | None = None
    error: str | None = None
    started_at: datetime
    finished_at: datetime | None = None

    model_config = {"from_attributes": True}


class AgentTaskResponse(BaseModel):
    id: int
    task_key: str
    task_type: str
    trigger: str
    industry_code: str | None = None
    adapter: str | None = None
    input: dict[str, Any]
    status: str
    progress: int
    stats: dict[str, Any] | None = None
    summary_text: str | None = None
    summary_json: dict[str, Any] | None = None
    error: str | None = None
    created_by: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class AgentTaskDetail(AgentTaskResponse):
    steps: list[AgentTaskStepResponse] = Field(default_factory=list)


class AgentTaskListResponse(BaseModel):
    total: int
    items: list[AgentTaskResponse]


__all__ = [
    "AgentTaskCreate",
    "AgentTaskDetail",
    "AgentTaskListResponse",
    "AgentTaskResponse",
    "AgentTaskStepResponse",
]
