from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

#: 安全整改 F6：正常简历表单 << 64KB；512KB 留足余量，400 层嵌套属攻击。
MAX_FORM_BYTES = 512 * 1024
MAX_FORM_DEPTH = 20


def _depth(value: object, cap: int) -> int:
    """迭代求最大嵌套深度（避免递归本身被炸栈）。"""
    stack: list[tuple[object, int]] = [(value, 1)]
    best = 1
    while stack:
        node, level = stack.pop()
        best = max(best, level)
        if level > cap:
            return level
        if isinstance(node, dict):
            stack.extend((v, level + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, level + 1) for v in node)
    return best


def _validate_resume_form(v: dict[str, Any]) -> dict[str, Any]:
    if _depth(v, MAX_FORM_DEPTH) > MAX_FORM_DEPTH:
        raise ValueError(f"表单嵌套过深（上限 {MAX_FORM_DEPTH} 层）")
    try:
        size = len(json.dumps(v, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise ValueError("表单无法序列化为 JSON") from exc
    if size > MAX_FORM_BYTES:
        raise ValueError(f"表单过大（{size} 字节，上限 {MAX_FORM_BYTES}）")
    return v


class ProfileForm(BaseModel):
    """简历表单（单一权威来源，整表覆盖）。"""
    resume_form: dict[str, Any] = Field(default_factory=dict)


class ProfileUpdate(BaseModel):
    resume_form: dict[str, Any]

    @field_validator("resume_form")
    @classmethod
    def check_resume_form(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _validate_resume_form(v)


class ProfileResponse(BaseModel):
    """GET/PUT /profile 返回体：仅 resume_form（展开结构由前端组装）。"""
    resume_form: dict[str, Any] = Field(default_factory=dict)


class SnapshotCreateResponse(BaseModel):
    task_id: str


class SnapshotPollResponse(BaseModel):
    """快照任务轮询。
    status: "running" | "done" | "failed"
    message: 仅 failed 时有
    snapshot_id: 仅 done 时有
    """
    status: str
    message: str | None = None
    snapshot_id: int | None = None


class SnapshotSummary(BaseModel):
    """快照列表项：id/serial_no/description/created_at，不含大 JSON。"""
    id: int
    serial_no: UUID
    description: str
    created_at: datetime


class SnapshotDetailResponse(BaseModel):
    """快照详情：冻结的 form/five_layers/dimension_scores + has_embedding。

    永不返回 embedding 向量本身。
    """
    id: int
    serial_no: UUID
    description: str
    created_at: datetime
    form: dict[str, Any] = Field(default_factory=dict)
    five_layers: dict[str, Any] = Field(default_factory=dict)
    dimension_scores: dict[str, Any] = Field(default_factory=dict)
    #: 证据池（C 方案）：旧快照/single 模式为 []。
    evidence_pool: list[dict[str, Any]] = Field(default_factory=list)
    has_embedding: bool
