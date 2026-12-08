"""补充缺失维度的合并与**单维重评**（Step 13，2026-10-26）。

用户拍板的规则：
- 补充页收的是**内容**（经历/技能/意向/学历…），不是让用户自评分数；
- 重评分**只补缺失维**（方案 B）：已有分数的维度一个字都不动，避免整份重解析把
  用户编辑过的五层覆盖掉、也让分数不会无理由抖动；
- 「暂时没有」是枚举回答，记在表单 `portrait_absent` 里，不调模型。

本模块做两件事：
1. `merge_supplement()`：把用户补充的结构化内容合并进 `ParsedResume` 形状的 dict；
2. `rescore_dimensions()`：为**指定维度**造 `user_supplement` 证据，再交给唯一的单维打分器
   （`dimension_scoring.py`，与主链路共用提示词/校验/闸门）。

> 2026-11-17（C 方案 M3）起，本模块不再自带打分提示词与 JSON 解析：
> 旧实现每次补评只发**一次**调用、且不产证据；现在逐维调用、有分必有证据。
"""

from __future__ import annotations

import json
import re
from typing import Any

from loguru import logger

from app.core.dimensions.rubrics import DIMENSIONS
from app.core.resume_agent.dimension_scoring import (
    GLOBAL_SUMMARY_LIMIT,
    apply_evidence_gate,
    score_dimensions,
)
from app.core.resume_agent.evidence import from_supplement, merge_pool, normalize_pool
from app.core.resume_agent.schemas import EvidenceItem


def _as_list(value: Any) -> list[str]:
    """把用户输入（列表 / 逗号顿号分隔的字符串）归一成去重的字符串列表。"""
    if isinstance(value, list):
        items = [str(v).strip() for v in value]
    elif isinstance(value, str):
        items = [p.strip() for p in re.split(r"[,，、;；\n]", value)]
    else:
        items = []
    out: list[str] = []
    for item in items:
        if item and item not in out:
            out.append(item)
    return out


def _ensure(dict_value: Any) -> dict:
    return dict_value if isinstance(dict_value, dict) else {}


def merge_supplement(parsed_data: dict, items: dict[str, dict]) -> dict:
    """把补充内容合并进解析结果（返回**新 dict**，不原地改）。

    结构对应 `gap_fields.GAP_FIELDS[*]["layer"]`：
    - `hard_skills`：技能/证书/语言/学历
    - `practice`：实习/项目/竞赛（统一进 `projects`，若给了公司则进 `work_experiences`）
    - `soft_skills`：标签 + 事例
    - `intention`：目标岗位/行业/城市/薪资
    - `traits`：优势 + 证据
    """
    merged = json.loads(json.dumps(parsed_data or {}, ensure_ascii=False))
    for dim, payload in (items or {}).items():
        if dim not in DIMENSIONS or not isinstance(payload, dict):
            continue

        if dim == "专业技术能力":
            hard = _ensure(merged.get("hard_skills"))
            tags = _as_list(payload.get("tags"))
            if tags:
                hard["tags"] = _as_list([*hard.get("tags", []), *tags])
            certs = _as_list(payload.get("certificates"))
            if certs:
                hard["certificates"] = _as_list([*hard.get("certificates", []), *certs])
            merged["hard_skills"] = hard

        elif dim == "实践经验背景":
            practice = _ensure(merged.get("practice"))
            entries = payload.get("entries")
            if isinstance(entries, dict):
                entries = [entries]
            for entry in entries or []:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("name") or "").strip()
                role = str(entry.get("role") or "").strip()
                period = str(entry.get("period") or "").strip()
                description = str(entry.get("description") or "").strip()
                if not (name or description):
                    continue
                if entry.get("is_work"):
                    practice.setdefault("work_experiences", []).append(
                        {
                            "company": name,
                            "position": role,
                            "period": period,
                            "description": description,
                        }
                    )
                else:
                    practice.setdefault("projects", []).append(
                        {
                            "name": name,
                            "role": role,
                            "period": period,
                            "description": description,
                        }
                    )
            merged["practice"] = practice

        elif dim == "通用软素质":
            soft = _ensure(merged.get("soft_skills"))
            tags = _as_list(payload.get("tags"))
            if tags:
                soft["tags"] = _as_list([*soft.get("tags", []), *tags])
            evidence = str(payload.get("evidence") or "").strip()
            if evidence and tags:
                existing = _ensure(soft.get("evidence"))
                existing[tags[0]] = evidence
                soft["evidence"] = existing
            merged["soft_skills"] = soft

        elif dim == "职业匹配度":
            intention = _ensure(merged.get("intention"))
            for key in ("target_position", "target_industry", "target_city"):
                values = _as_list(payload.get(key))
                if values:
                    intention[key] = values
            salary = str(payload.get("expected_salary") or "").strip()
            if salary:
                intention["expected_salary"] = {"raw": salary, "currency": "CNY"}
            merged["intention"] = intention

        elif dim == "成长潜力":
            traits = _ensure(merged.get("traits"))
            strengths = _as_list(payload.get("strengths"))
            if strengths:
                traits["strengths"] = _as_list([*traits.get("strengths", []), *strengths])
            evidence = _as_list(payload.get("evidence"))
            if evidence:
                traits["evidence"] = _as_list([*traits.get("evidence", []), *evidence])
            merged["traits"] = traits

        elif dim == "基础资质条件":
            hard = _ensure(merged.get("hard_skills"))
            education = payload.get("education")
            if isinstance(education, dict) and education:
                current = _ensure(hard.get("education"))
                current.update({k: v for k, v in education.items() if v})
                hard["education"] = current
            certs = _as_list(payload.get("certificates"))
            if certs:
                hard["certificates"] = _as_list([*hard.get("certificates", []), *certs])
            languages = _as_list(payload.get("languages"))
            if languages:
                hard["languages"] = _as_list([*hard.get("languages", []), *languages])
            merged["hard_skills"] = hard

    return merged


def _profile_text(parsed_data: dict) -> str:
    """把已解析画像压成一段可读文本（不把整份 JSON 塞进提示词）。"""
    from app.core.resume_agent.embedding_text import build_portrait_text
    from app.core.resume_agent.schemas import ParsedResume
    from app.core.resume_agent.tools.five_layer_mapper import map_to_five_layers

    try:
        layers = map_to_five_layers(ParsedResume.model_validate(parsed_data))
        return build_portrait_text(layers)
    except Exception:  # noqa: BLE001 - 形状不合法时退回空摘要，不让补充流程挂掉
        logger.warning("补充重评：画像摘要生成失败，退回空摘要")
        return ""


def _next_round_no(pool: list[EvidenceItem]) -> int:
    """下一轮补充证据的编号（`supp:<维>:<n>` 里取最大 n + 1）。"""
    rounds: list[int] = []
    for item in pool:
        if item.source != "user_supplement":
            continue
        try:
            rounds.append(int(item.id.rsplit(":", 1)[-1]))
        except (ValueError, IndexError):
            continue
    return max(rounds, default=0) + 1


async def rescore_dimensions(
    dims: list[str],
    parsed_data: dict,
    items: dict[str, dict],
) -> dict[str, Any]:
    """补评指定维度：**先造 `user_supplement` 证据，再交给唯一单维打分器**。

    与旧实现的差异（C 方案 M3）：
    - 返回的每维包含 `evidence_refs / snippet / reason / status / model`（可溯源）；
    - 合成证据就地并入 `parsed_data["evidence_pool"]`，`apply_rescores` 会随深拷贝带下去，
      从而保证「有分必有证据」在补评链路也成立；
    - 某维模型说"没证据"或调用失败 → 该维记 `None`（调用方置 null），其余维不受影响。

    ⚠️ 副作用：会就地补齐 `parsed_data["evidence_pool"]`（入参是调用方的局部副本）。
    """
    targets = [dim for dim in dims if dim in DIMENSIONS]
    if not targets:
        return {}

    pool = normalize_pool(parsed_data.get("evidence_pool") or [])
    round_no = _next_round_no(pool)
    new_items = [
        from_supplement(dim, items.get(dim) or {}, round_no=round_no) for dim in targets
    ]
    pool = merge_pool(pool, new_items)
    parsed_data["evidence_pool"] = [item.model_dump() for item in pool]

    profile_text = _profile_text(parsed_data)[:GLOBAL_SUMMARY_LIMIT]
    scores = await score_dimensions(
        targets, evidence_pool=pool, profile_text=profile_text
    )
    apply_evidence_gate(scores, pool)
    return {
        dim: (block.model_dump() if (block := scores.get(dim)) is not None else None)
        for dim in targets
    }


def apply_rescores(parsed_data: dict, scores: dict[str, Any]) -> dict:
    """把重评结果写回 `dimension_scoring.dimensions`（其它维保持原值）。

    写回后 `total_dim_score` 按非空维度均值重算；`evidence_refs/snippet/reason/status/model`
    也一并写回，保证补评后的分数同样可溯源。
    """
    merged = json.loads(json.dumps(parsed_data or {}, ensure_ascii=False))
    scoring = _ensure(merged.get("dimension_scoring"))
    dims = _ensure(scoring.get("dimensions"))

    for dim, detail in (scores or {}).items():
        if dim not in DIMENSIONS:
            continue
        if detail:
            dims[dim] = {
                "score": detail.get("score"),
                "sub_dimensions": detail.get("sub_dimensions", {}),
                "evidence_refs": detail.get("evidence_refs", []),
                "snippet": detail.get("snippet"),
                "reason": detail.get("reason"),
                "status": detail.get("status", "ok"),
                "model": detail.get("model"),
            }
        else:
            dims[dim] = {
                "score": None,
                "sub_dimensions": {},
                "evidence_refs": [],
                "status": "failed",
            }

    scored = [
        float(d["score"])
        for d in dims.values()
        if isinstance(d, dict) and isinstance(d.get("score"), (int, float))
    ]
    scoring["dimensions"] = dims
    scoring.setdefault("profile_type", "candidate")
    scoring["total_dim_score"] = round(sum(scored) / len(scored), 1) if scored else None
    merged["dimension_scoring"] = scoring
    return merged


__all__ = [
    "apply_rescores",
    "merge_supplement",
    "rescore_dimensions",
]
