"""单维打分器（C 方案 M3，2026-11-17）：**唯一**的"一维一次 LLM"实现。

它合并了此前散在 `supplement.py` 里的单维打分逻辑，并补上：

- 证据输入：本维证据（按 `supports_dimensions` 预过滤）+ 全局画像概要（≤800 字）；
- 并发/超时/重试：并发 3、单维 45s 超时、**仅调用异常重试一次**（校验失败不重试）；
- 顶层分修复：模型把"子维平均 6.83"写成 7.0 时按定义重算，而不是整维作废；
- 证据闸门：`validate_refs` 发现"有分无引用/引用不闭合"→ 该维置 null + `status=failed`
  （单维违规不连坐）。

主链路（S10 接线）与补充重评（`supplement.py`）共用本模块，避免两套提示词/校验漂移。
"""

from __future__ import annotations

import asyncio
from typing import Iterable

from loguru import logger
from pydantic import ValidationError

from app.core.dimensions.rubrics import DIMENSIONS, RUBRICS, SCALE_MAX, SCALE_MIN
from app.core.llm.gateway import get_llm_gateway
from app.core.llm.json_utils import parse_json_lenient
from app.core.log_privacy import log_safe_summary
from app.core.resume_agent.evidence import RefReport, validate_refs
from app.core.resume_agent.schemas import EvidenceItem, SubDimensionScores

#: 六维并发上限：3 是 ab_test 实测的平衡点（再高对网关不友好，收益也小）
DIM_CONCURRENCY = 3
#: 单维超时（秒）：留足余量，但也必须有上限，避免一维卡死拖垮整次解析
DIM_TIMEOUT_SECONDS = 45.0
#: 全局概要长度上限（字符）：给弱源维度补上下文，但不把全文塞进提示词
GLOBAL_SUMMARY_LIMIT = 800

_SCORING_RULES = """\
打分手则：
1. 只评本次指定的这一个维度，不要输出其它维度；
2. 先定锚点，再在锚点 ±0.5 内以 0.1 微调（如 6 → 6.3）；
3. 分数必须能对应到证据池里的具体条目（evidence_refs 只能引用给定 id）；
4. **证据里确实没有该维依据时给 null**（不要用 1 分或均值代替）；
5. 顶层维度分 = 其子维度等权平均；顶层给 null 时子维度也必须全为 null；
6. 禁止新增简历/补充材料里不存在的事实；reason 只说明依据哪条证据、对照哪档锚点。"""


def _dimension_block(dim: str) -> str:
    """只渲染**这一维**的锚点（控制 token；不把整份量表塞进提示词）。"""
    spec = RUBRICS["candidate"][dim]
    lines = [f"■ {dim}（看什么：{spec['focus']}）", "分数锚点："]
    for level in range(1, 11):
        lines.append(f"  - {level} 分：{spec['anchors'][level]}")
    lines.append("子维度：")
    for sub in DIMENSIONS[dim]:
        bands = spec["sub_anchors"][sub]
        lines.append(
            f"  - {sub}：低（1–4）{bands['low']}；达标（5–6）{bands['ok']}；高（7–10）{bands['high']}"
        )
    return "\n".join(lines)


def _evidence_lines(dim: str, pool: Iterable[EvidenceItem]) -> str:
    related = [item for item in pool if dim in item.supports_dimensions]
    if not related:
        return "（证据池中没有与本维度直接相关的条目；若确实无法指认证据，请给 null）"
    return "\n".join(
        f"- [{item.id}] {item.title or item.type}：{item.text}" for item in related
    )


def repair_top_score(data: dict) -> dict:
    """顶层分与子维平均不一致（>0.15）时，**按定义重算**顶层分。

    为什么不是拒绝：顶层分 = 子维等权平均是派生规则，模型写成 7.0 而子维均值 6.83
    属于四舍五入不一致，不是编造；直接置 null 会让一个本来有证据的维度白白丢失。
    """
    score = data.get("score")
    subs = data.get("sub_dimensions") or {}
    values = [v for v in subs.values() if isinstance(v, (int, float))]
    # 只在**量程内**的顶层分上做"按定义重算"：越界分（0/11/字符串）是契约错误，
    # 不能被修复掩盖过去（否则 11 会被悄悄改成子维均值）。
    in_scale = isinstance(score, (int, float)) and (
        SCALE_MIN - 1e-9 <= float(score) <= SCALE_MAX + 1e-9
    )
    if in_scale and values:
        average = round(sum(values) / len(values), 1)
        if abs(float(score) - average) > 0.15:
            data["score"] = average
    return data


def build_dimension_messages(
    dim: str,
    *,
    evidence_pool: Iterable[EvidenceItem],
    profile_text: str,
) -> list[dict[str, str]]:
    """构造单维打分消息（生产与沙箱共用同一份口径）。"""
    system = (
        f"你是一个严格的评分器：依据「全局画像概要」与「本维证据」，"
        f"只对指定的一个顶层维度按 1–{SCALE_MAX:.0f} 分制打分（保留一位小数）。\n\n"
        + _dimension_block(dim)
        + "\n\n"
        + _SCORING_RULES
        + "\n\n只输出一个合法 JSON 对象（对应这一维），形如："
        '{"dim": "%s", "score": 6.3, "sub_dimensions": {"子维名": 6.0}, '
        '"evidence_refs": ["p1"], "snippet": "≤40字摘句", "reason": "简短依据"}'
        "（score 为 null 表示证据里没有该维依据）。不要输出 markdown 代码块标记。"
        % dim
    )
    user = (
        f"本次只评维度：{dim}\n子维度：{'、'.join(DIMENSIONS[dim])}\n\n"
        f"## 全局画像概要\n{profile_text or '（无）'}\n\n"
        f"## 本维证据\n{_evidence_lines(dim, evidence_pool)}\n\n"
        "请按 Schema 输出本维度评分。"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _build_block(dim: str, data: dict, model: str | None) -> SubDimensionScores:
    data = repair_top_score(dict(data))
    block = SubDimensionScores.model_validate(
        {
            "score": data.get("score"),
            "sub_dimensions": data.get("sub_dimensions") or {},
            "evidence_refs": data.get("evidence_refs") or [],
            "snippet": data.get("snippet"),
            "reason": data.get("reason"),
            "model": model,
        }
    )
    if block.score is None:
        block.status = "no_evidence"
    return block


async def score_dimension(
    dim: str,
    *,
    evidence_pool: Iterable[EvidenceItem],
    profile_text: str,
    timeout: float = DIM_TIMEOUT_SECONDS,
) -> SubDimensionScores | None:
    """给**单维**打分；返回 `None` 表示该维失败（调用方据此置 null，不连坐）。

    重试策略：仅"调用本身失败"（供应商/网络/超时）重试 1 次；
    JSON 不合法或契约校验不过**不重试**（重试不会变好，只烧额度）。
    """
    messages = build_dimension_messages(
        dim, evidence_pool=evidence_pool, profile_text=profile_text
    )
    gateway = get_llm_gateway()

    for attempt in range(2):
        try:
            response = await asyncio.wait_for(
                gateway.ainvoke(messages, function_key="resume_parse"),
                timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001 - 供应商/网络/超时统一重试一次
            logger.warning(
                "维度打分调用失败 | dim={} | attempt={} | error_type={}",
                dim,
                attempt + 1,
                type(exc).__name__,
            )
            continue

        raw = response.content if isinstance(response.content, str) else str(response.content)
        try:
            data = parse_json_lenient(raw)
        except ValueError as exc:  # JSONDecodeError 是 ValueError 子类；错误不重试
            logger.warning(
                "维度打分输出不是合法 JSON | dim={} | error_type={} | output {}",
                dim,
                type(exc).__name__,
                log_safe_summary(raw),
            )
            return None

        metadata = getattr(response, "response_metadata", None)
        model = (
            metadata.get("model")
            if isinstance(metadata, dict)
            else getattr(metadata, "model", None)
        )
        try:
            return _build_block(dim, data, model=model)
        except ValidationError as exc:
            # 错误信息不带输入值（PII），只留字段路径
            locations = ";".join(
                ".".join(str(x) for x in error.get("loc", ())) for error in exc.errors()[:6]
            )
            logger.warning("维度打分契约不通过 | dim={} | at={}", dim, locations)
            return None

    return None


async def score_dimensions(
    dims: Iterable[str],
    *,
    evidence_pool: Iterable[EvidenceItem],
    profile_text: str,
    concurrency: int = DIM_CONCURRENCY,
) -> dict[str, SubDimensionScores | None]:
    """并发给多个维度打分（并发上限 `concurrency`）。"""
    targets = [dim for dim in dims if dim in DIMENSIONS]
    if not targets:
        return {}
    sem = asyncio.Semaphore(max(1, concurrency))
    pool = list(evidence_pool)

    async def _one(dim: str) -> tuple[str, SubDimensionScores | None]:
        async with sem:
            return dim, await score_dimension(
                dim, evidence_pool=pool, profile_text=profile_text
            )

    return dict(await asyncio.gather(*(_one(dim) for dim in targets)))


def apply_evidence_gate(
    scores: dict[str, SubDimensionScores | None],
    pool: Iterable[EvidenceItem],
) -> RefReport:
    """执行证据闸门：违规维置 `score=None, status="failed"`，其余不动。

    返回 `RefReport`（含软标签警告），便于调用方记日志/审计。
    """
    report = validate_refs(scores, list(pool))
    for violation in report.violations:
        block = scores.get(violation.dimension)
        if block is None:
            continue
        scores[violation.dimension] = SubDimensionScores(
            score=None,
            sub_dimensions={},
            status="failed",
            reason=f"证据闸门：{violation.kind}（{violation.detail}）",
        )
    if report.label_mismatch:
        logger.info(
            "维度打分的证据标签不一致（软警告，不影响分数） | dims={}",
            sorted(report.label_mismatch),
        )
    return report


__all__ = [
    "DIM_CONCURRENCY",
    "DIM_TIMEOUT_SECONDS",
    "GLOBAL_SUMMARY_LIMIT",
    "apply_evidence_gate",
    "build_dimension_messages",
    "repair_top_score",
    "score_dimension",
    "score_dimensions",
]
