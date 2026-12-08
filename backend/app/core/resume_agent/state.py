from __future__ import annotations

from typing import TypedDict


class ResumeState(TypedDict, total=False):
    resume_id: int
    user_id: int
    file_path: str

    raw_text: str
    page_count: int
    truncated: bool
    #: 调用方已把文本抽好 → `extract_pdf` 节点跳过抽取（审计 D）。
    #: ⚠ 必须在这里声明：LangGraph 按**节点的参数注解**过滤状态，没声明的键会被丢掉。
    skip_extract: bool

    parsed_resume: dict
    five_layers: dict
    dimension_scoring: dict | None
    basic_info: dict

    #: C 方案（2026-11-18）：抽取产出的证据池（dict 形状，便于 LangGraph state 序列化）
    evidence_pool: list[dict]
    #: `single`（回滚）/ `split`（默认）：决定图里走哪条打分链路
    scoring_mode: str
    #: 本次打分的可观测信息（调用数/非空维/失败维/闸门违规…），不参与匹配
    scoring_meta: dict
    #: 给用户看的非致命提示（"N 维未评分，可去补充"）
    warnings: list[str]

    profile_id: int
    embedding_content: str
    embedding: list[float] | None

    report_text: str

    status: str
    error_message: str | None
