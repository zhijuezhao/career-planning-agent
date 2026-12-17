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
    # 1=大类，2=细分（默认）
    level: int = Field(2, ge=1, le=2)
    parent_id: int | None = None


class FamilyUpdate(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    aliases: list[str] | None = None
    status: str | None = Field(None, max_length=20)
    sample_target: int | None = Field(None, ge=1, le=1000)
    priority: int | None = Field(None, ge=0, le=10000)
    is_active: bool | None = None
    notes: str | None = None
    level: int | None = Field(None, ge=1, le=2)
    # 显式传 null 表示移出大类（回到「未归类」）
    parent_id: int | None = None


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
    level: int = 2
    parent_id: int | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class FamilyTreeNode(BaseModel):
    """岗位树节点：大类（level=1）带 children；未归类细分挂在虚拟大类（id=null）下。"""

    id: int | None = None
    title: str
    level: int
    parent_id: int | None = None
    industry_code: str
    status: str = "approved"
    aliases: list[str] = Field(default_factory=list)
    sample_target: int = 5
    priority: int = 100
    is_active: bool = True
    is_virtual: bool = False
    profile_count: int = 0
    child_count: int = 0
    children: list["FamilyTreeNode"] = Field(default_factory=list)


class FamilyTreeResponse(BaseModel):
    total_families: int
    categories: int
    unassigned: int
    items: list[FamilyTreeNode]


class AutoClassifyRequest(BaseModel):
    industry_code: str = Field(..., max_length=64)


class CategoryRollupRequest(BaseModel):
    """重算大类汇总画像（不传行业 = 全部大类）。"""

    industry_code: str | None = Field(None, max_length=64)


class CategoryRollupResponse(BaseModel):
    categories: int = 0
    rolled: int = 0
    skipped: int = 0
    linked_profiles: int = 0
    backfilled_family_ids: int = 0
    skipped_reasons: list[str] = Field(default_factory=list)


class ClassifyAllRequest(BaseModel):
    """一键归类并重算：不传行业 = 全部启用中的行业。"""

    industry_codes: list[str] | None = None


class IndustryClassifyItem(BaseModel):
    industry_code: str
    name: str
    created_categories: int = 0
    assigned: int = 0
    remaining: int = 0
    note: str = ""
    error: str = ""


class ClassifyAllResponse(BaseModel):
    industries: list[IndustryClassifyItem] = Field(default_factory=list)
    total_created: int = 0
    total_assigned: int = 0
    failed: int = 0
    rollup: CategoryRollupResponse


class AutoClassifyResponse(BaseModel):
    created_categories: int
    assigned: int
    remaining: int
    note: str = ""
    tree: FamilyTreeResponse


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
    "AutoClassifyRequest",
    "AutoClassifyResponse",
    "BulkApproveRequest",
    "CategoryRollupRequest",
    "CategoryRollupResponse",
    "ClassifyAllRequest",
    "ClassifyAllResponse",
    "FamilyCreate",
    "FamilyListResponse",
    "FamilyResponse",
    "FamilyTreeNode",
    "FamilyTreeResponse",
    "FamilyUpdate",
    "GenerateFamiliesRequest",
    "IndustryCreate",
    "IndustryClassifyItem",
    "IndustryListResponse",
    "IndustryResponse",
    "IndustryUpdate",
]
