"""证据池的**纯函数**：归一、去重、上限、挂接校验、引用闭合（C 方案 M1，2026-11-17）。

为什么单独成模块
----------------
证据是"打分可溯源"的锚点，但模型输出不可控（越界 type、漏 id、null 数组、超量条目）。
这些规则如果散在抽取/打分/补评三处，迟早分叉；集中成纯函数后：

- 抽取层只负责"产原始条目"，归一逻辑只此一份；
- 打分/补评共用同一套 `validate_refs` 口径，报错信息一致；
- 单测直接覆盖边界，不依赖 LLM/DB。

两条硬规则（对应 P29「宁缺毋滥未固化」）
----------------------------------------
1. **有分必有引用**：某维有分数却没有任何 `evidence_refs` → 违规（`missing_refs`）；
2. **引用必须闭合**：引用的 id 不在池内 → 违规（`unknown_refs`）。

"标签不一致"是**软警告**：`supports_dimensions` 是模型打的启发式标签，
拿它当硬闸门会误杀"标签漏打但确实相关"的证据；而"引用不存在的 id"是编造，必须硬拦。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from loguru import logger

from app.core.dimensions.rubrics import DIMENSION_ORDER
from app.core.resume_agent.schemas import (
    EVIDENCE_TYPE_VALUES,
    EvidenceItem,
    SubDimensionScores,
)

#: 证据池上限：控制打分提示词 token（40 条 × ~120 字 ≈ 5k 字，够覆盖一份简历）
MAX_EVIDENCE_ITEMS = 40
#: 单条证据文本上限（抽取提示词要求 ≤120；这里留余量并硬截断，防模型超长）
MAX_EVIDENCE_TEXT_CHARS = 200

#: `source_layer` 的规范格式：`practice.work_experiences[0]` / `hard_skills.education`
_LAYER_SEGMENT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(?:\[(\d+)\])?$")
_POOL_ID_RE = re.compile(r"^p(\d+)$")

#: 维度 → 补充证据的 type（用户填的内容大致属于哪类事实）
_SUPPLEMENT_TYPE: dict[str, str] = {
    "专业技术能力": "other",
    "实践经验背景": "work",
    "通用软素质": "soft",
    "职业匹配度": "intention",
    "成长潜力": "course",
    "基础资质条件": "education",
}

_DIMENSION_SET = set(DIMENSION_ORDER)


# ── 基础工具 ─────────────────────────────────────────────────────────────────


def _non_empty(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict, tuple)):
        return len(value) > 0
    return True


def _dedupe_list(values: Iterable[object]) -> list[str]:
    out: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in out:
            out.append(text)
    return out


def pool_ids(pool: Iterable[EvidenceItem]) -> set[str]:
    return {item.id for item in pool if item.id}


def sort_pool(pool: Iterable[EvidenceItem]) -> list[EvidenceItem]:
    """按 id **稳定**排序（快照去重要求同一份证据每次序列化完全一致）。

    `p2` 必须排在 `p10` 前面 —— 纯字符串排序会反过来，导致 form 比较失真。
    """

    def key(item: EvidenceItem) -> tuple[int, int, str]:
        match = _POOL_ID_RE.match(item.id)
        if match:
            return (0, int(match.group(1)), "")
        return (1, 0, item.id)

    return sorted(pool, key=key)


def _source_layer_exists(path: str | None, five_layers: dict | None) -> bool:
    """`source_layer` 是否真的指向五层里的**非空**内容（双投影一致性检查）。"""
    if not path or not isinstance(five_layers, dict):
        return False
    segments = path.split(".")
    node: object = five_layers.get(segments[0])
    if not _non_empty(node):
        return False
    for segment in segments[1:]:
        match = _LAYER_SEGMENT_RE.match(segment)
        if not match or not isinstance(node, dict):
            return False
        node = node.get(match.group(1))
        index = match.group(2)
        if index is not None:
            if not isinstance(node, list) or int(index) >= len(node):
                return False
            node = node[int(index)]
        if not _non_empty(node):
            return False
    return True


# ── 证据池归一 ───────────────────────────────────────────────────────────────


def normalize_pool(
    pool: Iterable[EvidenceItem | dict] | None,
    *,
    five_layers: dict | None = None,
    max_items: int = MAX_EVIDENCE_ITEMS,
) -> list[EvidenceItem]:
    """把模型/用户产的原始条目归一成**可直接入库**的证据池。

    规则（顺序即执行顺序）：
    1. 逐条 `model_validate`（坏形状丢弃，不连坐整池）；
    2. `type` 越界 → `other`；`supports_dimensions` 按六维白名单过滤 + 去重；
    3. `skills` 去空去重；`text` 去空白后为空 → 丢弃（无法引用的证据没有意义）；
    4. id 去重（保留先出现者）；空 id 自动补号 `p{n}`（避开已占用编号）；
    5. `source_layer` 给了 `five_layers` 就校验，指不到非空内容 → **清空该字段**（不丢条目）；
    6. 超上限按"覆盖维数多、有挂接"优先保留，最终仍按原顺序输出（保证可预期）。
    """
    if not pool:
        return []

    normalized: list[EvidenceItem] = []
    seen_ids: set[str] = set()
    for raw in pool:
        try:
            item = raw if isinstance(raw, EvidenceItem) else EvidenceItem.model_validate(raw)
            # 纯函数约定：不改调用方的对象（补评会在同一份池上反复合并）
            item = item.model_copy(deep=True)
        except Exception:  # noqa: BLE001 - 单条坏数据不该拖垮整池
            logger.warning("证据条目形状不合法，已丢弃 | raw_type={}", type(raw).__name__)
            continue

        item.type = item.type if item.type in EVIDENCE_TYPE_VALUES else "other"
        item.supports_dimensions = _dedupe_list(
            dim for dim in item.supports_dimensions if dim in _DIMENSION_SET
        )
        item.skills = _dedupe_list(item.skills)
        item.text = item.text.strip()
        item.title = item.title.strip()
        if not item.text:
            continue

        if item.id:
            if item.id in seen_ids:
                continue
        seen_ids.add(item.id)
        normalized.append(item)

    # 空 id 补号：避开已有 `pN`，从 1 开始找空位
    used_numbers = {
        int(match.group(1))
        for item in normalized
        if (match := _POOL_ID_RE.match(item.id))
    }
    next_index = 1
    for item in normalized:
        if item.id:
            continue
        while next_index in used_numbers:
            next_index += 1
        item.id = f"p{next_index}"
        used_numbers.add(next_index)

    # 挂接校验：指不到五层非空内容 → 清空字段（保留条目，打分仍可用 text）
    if five_layers is not None:
        for item in normalized:
            if item.source_layer and not _source_layer_exists(item.source_layer, five_layers):
                logger.warning(
                    "证据 source_layer 指向空内容，已清空 | id={} | path={}",
                    item.id,
                    item.source_layer,
                )
                item.source_layer = None

    # 超上限：优先保留覆盖维数多的、有挂接的；其余丢弃（顺序恢复为原始顺序）
    if len(normalized) > max_items:
        ranked = sorted(
            range(len(normalized)),
            key=lambda index: (
                -len(normalized[index].supports_dimensions),
                0 if normalized[index].source_layer else 1,
                index,
            ),
        )
        keep = set(ranked[:max_items])
        logger.warning(
            "证据池超上限，已截断 | total={} | keep={}", len(normalized), max_items
        )
        normalized = [item for index, item in enumerate(normalized) if index in keep]

    return normalized


def merge_pool(
    pool: Iterable[EvidenceItem] | None,
    new_items: Iterable[EvidenceItem | dict] | None,
    *,
    five_layers: dict | None = None,
) -> list[EvidenceItem]:
    """合并两批证据（补评用）：归一后去重，不原地修改入参。"""
    merged: list[EvidenceItem] = []
    for item in pool or []:
        merged.append(item.model_copy(deep=True))
    for raw in new_items or []:
        merged.append(raw.model_copy(deep=True) if isinstance(raw, EvidenceItem) else raw)
    return normalize_pool(merged, five_layers=five_layers)


# ── 用户补充证据 ─────────────────────────────────────────────────────────────


def _payload_text(payload: dict) -> str:
    parts: list[str] = []
    for key, value in (payload or {}).items():
        if not _non_empty(value):
            continue
        if isinstance(value, (list, tuple)):
            rendered = "、".join(str(v) for v in value if str(v).strip())
        elif isinstance(value, dict):
            rendered = "；".join(
                f"{k}:{v}" for k, v in value.items() if _non_empty(v)
            )
        else:
            rendered = str(value).strip()
        if rendered:
            parts.append(f"{key}: {rendered}")
    return "；".join(parts)[:MAX_EVIDENCE_TEXT_CHARS]


def from_supplement(dim: str, payload: dict, round_no: int) -> EvidenceItem:
    """用户补充的内容 → 一条 `user_supplement` 证据。

    为什么必须造这条证据：Step 13 的补评会写分数；如果分数没有证据引用，
    「有分必有证据」不变式当场破，且下一轮补评/审计无法解释"这个分哪来的"。
    """
    if dim not in _DIMENSION_SET:
        raise ValueError(f"未知维度：{dim!r}")

    skills = payload.get("tags") if isinstance(payload.get("tags"), list) else []
    text = _payload_text(payload) or f"用户补充了「{dim}」相关材料"
    return EvidenceItem(
        id=f"supp:{dim}:{round_no}",
        type=_SUPPLEMENT_TYPE.get(dim, "other"),
        title=f"用户补充：{dim}",
        text=text,
        skills=_dedupe_list(skills or []),
        supports_dimensions=[dim],
        source="user_supplement",
        source_layer=None,
    )


# ── 引用闭合 ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class RefViolation:
    dimension: str
    #: missing_refs（有分无引用）/ unknown_refs（引用不在池内）/ refs_without_score（无分却引用）
    kind: str
    detail: str


@dataclass
class RefReport:
    """`validate_refs` 的判定结果：失败项让调用方把该维置 null，警告项只记录。"""

    violations: list[RefViolation] = field(default_factory=list)
    #: 软警告：某维引用的条目没有把它标进 supports_dimensions（启发式标签不可靠）
    label_mismatch: dict[str, list[str]] = field(default_factory=dict)

    @property
    def offending_dimensions(self) -> list[str]:
        """违规维（调用方据此置 `score=None, status="failed"`，其余维不动）。"""
        seen: list[str] = []
        for violation in self.violations:
            if violation.dimension not in seen:
                seen.append(violation.dimension)
        return seen

    @property
    def ok(self) -> bool:
        return not self.violations


def validate_refs(
    dimensions: dict[str, SubDimensionScores | None] | None,
    pool: Iterable[EvidenceItem] | None,
) -> RefReport:
    """校验"有分必有引用、引用必须闭合"（硬约束）与标签一致性（软警告）。

    只报告、不改数据：置 null 是打分服务的事（单维违规不连坐整份画像）。
    """
    report = RefReport()
    if not dimensions:
        return report
    items = {item.id: item for item in (pool or []) if item.id}

    for dim in DIMENSION_ORDER:
        block = dimensions.get(dim)
        if block is None:
            continue
        refs = list(block.evidence_refs or [])
        if block.score is not None and not refs:
            report.violations.append(
                RefViolation(dim, "missing_refs", "有分数但没有任何证据引用")
            )
            continue
        if block.score is None and refs:
            report.violations.append(
                RefViolation(dim, "refs_without_score", "没有分数却引用了证据")
            )
            continue
        unknown = [ref for ref in refs if ref not in items]
        if unknown:
            report.violations.append(
                RefViolation(dim, "unknown_refs", f"引用了池中不存在的证据：{unknown}")
            )
        mismatched = [
            ref
            for ref in refs
            if ref in items and dim not in items[ref].supports_dimensions
        ]
        if mismatched:
            report.label_mismatch[dim] = mismatched
    return report


__all__ = [
    "MAX_EVIDENCE_ITEMS",
    "MAX_EVIDENCE_TEXT_CHARS",
    "RefReport",
    "RefViolation",
    "from_supplement",
    "merge_pool",
    "normalize_pool",
    "pool_ids",
    "sort_pool",
    "validate_refs",
]
