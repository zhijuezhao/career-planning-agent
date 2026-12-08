"""画像完整度与补充接口的 schema（Step 13，2026-10-26）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class GapField(BaseModel):
    """一个待填字段（前端按 `widget` 渲染控件）。"""

    key: str
    label: str
    widget: str = "text"
    required: bool = False
    entry_fields: list[dict[str, str]] | None = None


class PortraitGap(BaseModel):
    """一个缺失维度的补充说明。"""

    dimension: str
    #: 合并回解析结果的层（hard_skills / practice / soft_skills / intention / traits）
    layer: str
    hint: str
    fields: list[GapField]
    #: "暂时没有"的勾选项文案（后端下发，前后端不要各写一份）
    declared_absent_label: str


class PortraitGapsResponse(BaseModel):
    resume_id: int
    #: 每个维度要么有分、要么被显式声明"暂时没有"
    complete: bool
    #: 六维全空且无声明 —— 通常是解析失败/扫描件，应引导重传而不是手工填
    blank: bool
    scored: dict[str, float] = Field(default_factory=dict)
    declared_absent: list[str] = Field(default_factory=list)
    missing: list[PortraitGap] = Field(default_factory=list)
    #: 该简历评分用的量表版本（十分制切换后用于"能不能和岗位画像混算"）
    rubric_version: str | None = None


class SupplementRequest(BaseModel):
    """补充提交：填内容 和/或 勾"暂时没有"。"""

    #: `{维度: {字段: 值}}` —— 只收用户真的填了的维度
    items: dict[str, dict[str, Any]] = Field(default_factory=dict)
    #: 用户显式声明"暂时没有"的维度（枚举回答，不是自由文本）
    declared_absent: list[str] = Field(default_factory=list)


class SupplementResponse(PortraitGapsResponse):
    """补充后的结果：新的 gaps + 可直接回填表单的解析结果。"""

    five_layers: dict[str, Any] | None = None
    dimension_scoring: dict[str, Any] | None = None
    #: 本轮真的被重评的维度（LLM 说"没证据"的维仍会留在 missing 里）
    rescored: list[str] = Field(default_factory=list)
    #: 降级提示（审计 J）：评分服务不可用时，用户内容已保存、该维仍缺，可重试
    warning: str | None = None
    #: 因"本轮同时填了内容"而被忽略的"暂时没有"声明（审计 K：内容优先，避免数据自相矛盾）
    ignored_declared_absent: list[str] = Field(default_factory=list)


__all__ = [
    "GapField",
    "PortraitGap",
    "PortraitGapsResponse",
    "SupplementRequest",
    "SupplementResponse",
]
