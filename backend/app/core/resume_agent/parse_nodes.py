"""简历解析链路节点（S6 迁移 + S10 拆分打分接线，2026-11-18）。

两条链路共用同一份图：

- `split`（默认）：`extract_pdf → extract_profile → score_dimensions → map_layers`
  抽取只产五层+证据池；打分逐维调用（`dimension_scoring`），证据可溯源、单维失败隔离。
- `single`（回滚）：`extract_pdf → parse_resume → map_layers`
  现状单次调用（五层+六维同出），无证据字段；出问题时改 env 即可切回。

为什么节点内部 `import`：`pdf_text_extractor/resume_parser/extractor` 依赖较重
（pdfplumber、LLM 网关），延迟导入让"只测图结构"的用例不加载它们，也让测试 patch 稳定。
"""

from __future__ import annotations

from loguru import logger

from app.core.resume_agent.state import ResumeState


async def node_extract_pdf(state: ResumeState) -> dict:
    # 调用方已经抽好文本（上传接口在线程里抽过一次，审计 D）→ 直接跳过。
    # 为什么必须跳过：`_extract_pdf_text` 是**同步**的 pdfplumber 调用，在 async 节点里
    # 直接执行会阻塞事件循环；而且同一份 PDF 抽两遍纯属浪费（1 页约 0.2s，大文件更久）。
    if state.get("skip_extract"):
        logger.info("PDF already extracted, skip | resume_id={}", state["resume_id"])
        return {"status": "parsing"}

    from app.core.resume_agent.tools.pdf_text_extractor import _extract_pdf_text

    result = _extract_pdf_text(state["file_path"])
    logger.info("PDF extracted | resume_id={} | pages={}", state["resume_id"], result["page_count"])
    return {
        "raw_text": result["raw_text"],
        "page_count": result["page_count"],
        "truncated": result["truncated"],
        "status": "parsing",
    }


async def node_extract_profile(state: ResumeState) -> dict:
    """split 链路：一次 LLM 只做事实抽取（五层 + 证据池，禁出分）。"""
    from app.core.resume_agent.tools.extractor import _extract_profile

    result = await _extract_profile(state["raw_text"])
    evidence = [item.model_dump() for item in result.evidence_pool]
    logger.info(
        "Profile extracted | resume_id={} | evidence={}",
        state["resume_id"],
        len(evidence),
    )
    return {
        "parsed_resume": result.profile.model_dump(),
        "evidence_pool": evidence,
        "basic_info": result.profile.basic_info.model_dump(),
        "status": "extracted",
    }


async def node_parse_resume(state: ResumeState) -> dict:
    """single 链路（回滚通道）：一次 LLM 同时出五层 + 六维。"""
    from app.core.resume_agent.tools.resume_parser import _parse_resume

    parsed = await _parse_resume(state["raw_text"])
    logger.info("Resume parsed (single mode) | resume_id={}", state["resume_id"])
    return {
        "parsed_resume": parsed,
        "basic_info": parsed.get("basic_info", {}),
        "dimension_scoring": parsed.get("dimension_scoring"),
        "status": "parsed",
    }


async def node_score_dimensions(state: ResumeState) -> dict:
    """split 链路：逐维打分 + 证据闸门，产出六键齐全的 `dimension_scoring`。"""
    from app.core.dimensions.rubrics import DIMENSION_ORDER
    from app.core.resume_agent.dimension_scoring import (
        GLOBAL_SUMMARY_LIMIT,
        apply_evidence_gate,
        score_dimensions,
    )
    from app.core.resume_agent.embedding_text import build_portrait_text
    from app.core.resume_agent.evidence import normalize_pool
    from app.core.resume_agent.schemas import DimensionScoring, ParsedResume
    from app.core.resume_agent.tools.five_layer_mapper import map_to_five_layers

    profile = ParsedResume.model_validate(state["parsed_resume"])
    pool = normalize_pool(state.get("evidence_pool") or profile.evidence_pool)
    profile_text = build_portrait_text(map_to_five_layers(profile))[:GLOBAL_SUMMARY_LIMIT]

    scores = await score_dimensions(
        list(DIMENSION_ORDER),
        evidence_pool=pool,
        profile_text=profile_text,
    )
    report = apply_evidence_gate(scores, pool)

    dims = {dim: scores.get(dim) for dim in DIMENSION_ORDER}
    scoring = DimensionScoring(dimensions=dims)

    warnings: list[str] = []
    failed = [dim for dim, block in dims.items() if block is None or block.status == "failed"]
    no_evidence = [
        dim
        for dim, block in dims.items()
        if block is not None and block.score is None and block.status != "failed"
    ]
    if failed:
        warnings.append(f"{len(failed)} 个维度打分失败：{'、'.join(failed)}（可稍后重试或补充）")
    if no_evidence:
        warnings.append(f"{len(no_evidence)} 个维度没有证据：{'、'.join(no_evidence)}（可去补充面板填充）")

    meta = {
        "mode": "split",
        "dims_ok": sum(1 for b in dims.values() if b is not None and b.score is not None),
        "dims_no_evidence": len(no_evidence),
        "dims_failed": len(failed),
        "evidence_count": len(pool),
        "violations": [v.kind for v in report.violations],
        "label_mismatch": sorted(report.label_mismatch),
    }
    logger.info("Dimensions scored | resume_id={} | {}", state["resume_id"], meta)
    return {
        "dimension_scoring": scoring.model_dump(),
        "scoring_meta": meta,
        "warnings": warnings,
        "status": "scored",
    }


async def node_map_layers(state: ResumeState) -> dict:
    from app.core.resume_agent.schemas import ParsedResume
    from app.core.resume_agent.tools.five_layer_mapper import map_to_five_layers

    parsed = ParsedResume.model_validate(state["parsed_resume"])
    layers = map_to_five_layers(parsed)
    logger.info("Five layers mapped | resume_id={}", state["resume_id"])
    return {"five_layers": layers}


__all__ = [
    "node_extract_pdf",
    "node_extract_profile",
    "node_map_layers",
    "node_parse_resume",
    "node_score_dimensions",
]
