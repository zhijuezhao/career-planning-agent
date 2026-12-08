"""解析-only 图（2026-11-18，C 方案 S10）：按 `RESUME_SCORING_MODE` 走两条链路。

- `split`（默认）：`extract_pdf → extract_profile → score_dimensions → map_layers`
- `single`（回滚）：`extract_pdf → parse_resume → map_layers`

两条链路都保留：
- `skip_extract` + `raw_text`：上传接口已在线程里抽过一次文本（审计 D），图里不重复抽；
- `parse_resume_only()` 返回结构：`five_layers / dimension_scoring / parsed_resume /
  raw_text / page_count / evidence_pool / scoring_meta / warnings / scoring_mode`。
"""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from app.config import get_settings
from app.core.resume_agent.parse_nodes import (
    node_extract_pdf,
    node_extract_profile,
    node_map_layers,
    node_parse_resume,
    node_score_dimensions,
)

SCORING_MODES = ("single", "split")


class ParseState(TypedDict, total=False):
    resume_id: int
    file_path: str
    raw_text: str
    page_count: int
    truncated: bool
    #: 调用方已把文本抽好（上传接口走线程抽取）→ `extract_pdf` 节点直接跳过
    skip_extract: bool
    scoring_mode: str
    parsed_resume: dict[str, Any]
    evidence_pool: list[dict]
    five_layers: dict[str, Any]
    dimension_scoring: dict[str, Any]
    scoring_meta: dict[str, Any]
    warnings: list[str]
    status: str
    error: str | None


def resolve_scoring_mode(scoring_mode: str | None = None) -> str:
    """决定本次用哪条链路：显式入参 > env `RESUME_SCORING_MODE` > 默认 split。

    写错名字**直接抛**（与 `agent_strategy` 同一原则）：静默回退会让人以为改了配置。
    """
    mode = scoring_mode or get_settings().resume_scoring_mode or "split"
    if mode not in SCORING_MODES:
        raise ValueError(f"未知的简历打分模式：{mode!r}（可选 {SCORING_MODES}）")
    return mode


def build_parse_graph(scoring_mode: str | None = None):
    """编译解析图（结构随模式变化；图很小，每次现编不贵）。"""
    mode = resolve_scoring_mode(scoring_mode)
    graph = StateGraph(ParseState)
    graph.add_node("extract_pdf", node_extract_pdf)
    graph.add_node("map_layers", node_map_layers)
    graph.set_entry_point("extract_pdf")

    if mode == "single":
        graph.add_node("parse_resume", node_parse_resume)
        graph.add_edge("extract_pdf", "parse_resume")
        graph.add_edge("parse_resume", "map_layers")
    else:
        graph.add_node("extract_profile", node_extract_profile)
        graph.add_node("score_dimensions", node_score_dimensions)
        graph.add_edge("extract_pdf", "extract_profile")
        graph.add_edge("extract_profile", "score_dimensions")
        graph.add_edge("score_dimensions", "map_layers")

    graph.add_edge("map_layers", END)
    return graph.compile()


async def parse_resume_only(
    file_path: str,
    resume_id: int,
    *,
    raw_text: str | None = None,
    page_count: int = 0,
    truncated: bool = False,
    scoring_mode: str | None = None,
) -> dict[str, Any]:
    """解析 PDF → 返回图谱产物（不落库）。

    `raw_text` 由调用方传入时**跳过抽取节点**（审计 D）：上传接口已经在
    `asyncio.to_thread(_extract_pdf_text, ...)` 里抽过一次并做过空文本闸门。
    """
    mode = resolve_scoring_mode(scoring_mode)
    graph = build_parse_graph(mode)
    state: dict[str, Any] = {
        "resume_id": resume_id,
        "file_path": file_path,
        "scoring_mode": mode,
        "warnings": [],
    }
    if raw_text is not None:
        state.update(
            {
                "raw_text": raw_text,
                "page_count": page_count,
                "truncated": truncated,
                "skip_extract": True,
            }
        )
    out = await graph.ainvoke(state)

    parsed = dict(out.get("parsed_resume") or {})
    dimension_scoring = out.get("dimension_scoring")
    if dimension_scoring is not None:
        parsed["dimension_scoring"] = dimension_scoring
    evidence_pool = out.get("evidence_pool") or parsed.get("evidence_pool") or []
    if evidence_pool:
        parsed["evidence_pool"] = evidence_pool

    return {
        "five_layers": out.get("five_layers"),
        "dimension_scoring": dimension_scoring,
        "parsed_resume": parsed,
        "evidence_pool": evidence_pool,
        "scoring_meta": out.get("scoring_meta") or {"mode": mode},
        "warnings": list(out.get("warnings") or []),
        "scoring_mode": mode,
        "raw_text": out.get("raw_text"),
        "page_count": out.get("page_count", page_count),
    }
