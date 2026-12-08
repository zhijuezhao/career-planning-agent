"""简历**抽取服务**（C 方案 M2，2026-11-17）：一次 LLM 只做事实抽取 + 证据池。

与现状 `tools/resume_parser._parse_resume` 的分工：

- `resume_parser`：单次调用同时出五层 + 六维（**保留**，作为 `single` 回滚模式）；
- `extractor`：只出五层 + 证据池，**不出分**；打分由 `dimension_scoring` 独立完成（S9）。

失败分类（`ExtractionError.kind`）：
- `provider_error`：网关/网络/额度异常；
- `json_invalid`：模型输出不是合法 JSON；
- `schema_invalid`：JSON 合法但不符合契约（PII 安全：错误信息只带字段路径与错误类型）。

日志纪律（审计 G）：**不打印简历/模型输出正文**，只用 `log_safe_summary`（长度 + 指纹）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from loguru import logger
from pydantic import ValidationError

from app.core.llm.gateway import get_llm_gateway
from app.core.llm.json_utils import parse_json_lenient
from app.core.llm.prompts.resume_extraction import build_extraction_messages
from app.core.log_privacy import log_safe_summary
from app.core.resume_agent.evidence import normalize_pool
from app.core.resume_agent.schemas import EvidenceItem, ParsedResume
from app.core.resume_agent.tools.five_layer_mapper import map_to_five_layers

#: 抽取失败的三种类型（供上层映射成错误码/状态，别在调用处猜异常字符串）
EXTRACTION_ERROR_KINDS = ("provider_error", "json_invalid", "schema_invalid")


class ExtractionError(Exception):
    """抽取失败（带可判定的 `kind`）。"""

    def __init__(self, kind: str, message: str) -> None:
        if kind not in EXTRACTION_ERROR_KINDS:
            raise ValueError(f"未知抽取错误类型：{kind!r}")
        super().__init__(message)
        self.kind = kind


@dataclass
class ExtractionResult:
    """抽取产物：五层结构 + 归一后的证据池（**不含任何分数**）。"""

    profile: ParsedResume
    five_layers: dict[str, Any]
    evidence_pool: list[EvidenceItem]
    model: str | None = None
    #: 模型越界输出了分数并被丢弃（提示词禁止，但模型不保证听话）
    dropped_dimension_scoring: bool = False


def _model_name(response: Any) -> str | None:
    metadata = getattr(response, "response_metadata", None)
    if isinstance(metadata, dict):
        return metadata.get("model")
    return getattr(metadata, "model", None)


def _validation_summary(exc: ValidationError) -> str:
    """Pydantic 错误 → **不含输入值**的摘要（避免 PII 进日志/错误信息）。"""
    parts: list[str] = []
    for error in exc.errors()[:8]:
        location = ".".join(str(item) for item in error.get("loc", ()))
        parts.append(f"{location}:{error.get('type')}")
    return "; ".join(parts) or "contract_violation"


async def _extract_profile(raw_text: str) -> ExtractionResult:
    """抽取入口（S10 的 `extract_profile` 节点会调它）。"""
    messages = build_extraction_messages(raw_text)
    try:
        response = await get_llm_gateway().ainvoke(messages, function_key="resume_parse")
    except Exception as exc:  # noqa: BLE001 - 网关/网络/额度都归 provider_error
        logger.warning("简历抽取：模型调用失败 | error_type={}", type(exc).__name__)
        raise ExtractionError(
            "provider_error", f"模型调用失败（{type(exc).__name__}）"
        ) from exc

    raw = response.content if isinstance(response.content, str) else str(response.content)
    try:
        data = parse_json_lenient(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        logger.warning(
            "简历抽取：JSON 不合法 | output {} | error_type={}",
            log_safe_summary(raw),
            type(exc).__name__,
        )
        raise ExtractionError(
            "json_invalid", f"模型输出不是合法 JSON（{log_safe_summary(raw)}）"
        ) from exc

    # 抽取层**禁止出分**：模型越界输出分数就丢弃，别让"抽取夹带评价"污染下游。
    dropped_scoring = data.pop("dimension_scoring", None) is not None
    if dropped_scoring:
        logger.warning("简历抽取：模型越界输出 dimension_scoring，已丢弃")

    try:
        profile = ParsedResume.model_validate(data)
    except ValidationError as exc:
        summary = _validation_summary(exc)
        logger.warning("简历抽取：结构不符合契约 | {}", summary)
        raise ExtractionError("schema_invalid", f"抽取结果不符合契约：{summary}") from exc

    five_layers = map_to_five_layers(profile)
    pool = normalize_pool(profile.evidence_pool, five_layers=five_layers)
    # 池归一后回填到 profile：后续 S10 合并/落库只有一个证据来源
    profile.evidence_pool = pool
    return ExtractionResult(
        profile=profile,
        five_layers=five_layers,
        evidence_pool=pool,
        model=_model_name(response),
        dropped_dimension_scoring=dropped_scoring,
    )


__all__ = [
    "EXTRACTION_ERROR_KINDS",
    "ExtractionError",
    "ExtractionResult",
    "_extract_profile",
]
