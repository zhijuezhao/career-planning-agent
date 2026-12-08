from datetime import datetime

from pydantic import BaseModel


class ResumeStatusResponse(BaseModel):
    resume_id: int
    status: str
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ResumeDetailResponse(BaseModel):
    resume_id: int
    file_name: str
    status: str
    page_count: int | None = None
    parsed_data: dict
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ResumeUploadResponse(BaseModel):
    resume_id: int
    status: str  # "parsed" | "parsed_blank"
    five_layers: dict | None = None
    dimension_scoring: dict | None = None
    #: 本次评分用的量表版本（2026-10-25 十分制）。
    #: 前端回填表单时要带回来，快照据此冻结"这批分数按哪版标准打的"。
    rubric_version: str | None = None
    #: 解析健康度警告（2026-10-26 审计 B）：非空 = "接口成功但内容不可用"，
    #: 前端应提示换文件或去补充面板；None = 解析结果健康。
    warning: str | None = None
    #: 证据池（C 方案，2026-11-18）：前端确认画像时随表单回传，快照据此冻结。
    #: `single` 模式（回滚通道）没有证据字段 → []。
    evidence_pool: list[dict] | None = None
    #: 打分可观测信息（非空维/失败维/闸门违规数），仅用于前端提示与排障，不参与匹配。
    scoring_meta: dict | None = None

    model_config = {"from_attributes": True}
