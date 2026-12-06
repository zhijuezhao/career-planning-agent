"""行业字典与岗位族 API 契约（F1）。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class IndustryCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=100)
    aliases: list[str] = Field(default_factory=list)
    level: int = Field(1, ge=1, le=5)
    parent_code: str | None = Field(None, max_length=64)


class IndustryUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    aliases: list[str] | None = None
    level: int | None = Field(None, ge=1, le=5)
    parent_code: str | None = Field(None, max_length=64)
    is_active: bool | None = None


class IndustryResponse(BaseModel):
    code: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    level: int
    parent_code: str | None = None
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class FamilyCreate(BaseModel):
    industry_code: str = Field(..., max_length=64)
    title: str = Field(..., min_length=1, max_length=200)
    aliases: list[str] = Field(default_factory=list)
    source: str = Field("manual", max_length=20)
    status: str = Field("draft", max_length=20)
    sample_target: int = Field(5, ge=1, le=1000)
    priority: int = Field(100, ge=0, le=10000)


class FamilyUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    aliases: list[str] | None = None
    status: str | None = Field(None, max_length=20)
    sample_target: int | None = Field(None, ge=1, le=1000)
    priority: int | None = Field(None, ge=0, le=10000)
    is_active: bool | None = None
    notes: str | None = None


class FamilyResponse(BaseModel):
    id: int
    industry_code: str
    title: str
    title_key: str
    aliases: list[str] = Field(default_factory=list)
    source: str
    status: str
    sample_target: int
    priority: int
    is_active: bool
    notes: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class GenerateFamiliesRequest(BaseModel):
    industry_code: str
    limit: int = Field(10, ge=1, le=30)


class BulkApproveRequest(BaseModel):
    family_ids: list[int] = Field(default_factory=list)


class FamilyListResponse(BaseModel):
    total: int
    items: list[FamilyResponse]


class IndustryListResponse(BaseModel):
    total: int
    items: list[IndustryResponse]


__all__ = [
    "BulkApproveRequest",
    "FamilyCreate",
    "FamilyListResponse",
    "FamilyResponse",
    "FamilyUpdate",
    "GenerateFamiliesRequest",
    "IndustryCreate",
    "IndustryListResponse",
    "IndustryResponse",
    "IndustryUpdate",
]
