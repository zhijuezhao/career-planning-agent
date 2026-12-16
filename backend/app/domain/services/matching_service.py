from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.matching import match_user_to_jobs_with_fallback
from app.core.matching.job_matcher import ScaleMismatchError
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.services.match_record_service import save_match_run
from app.schemas.matching import MatchAnalysis, MatchResultItem


@dataclass
class MatchRunOutcome:
    """一次匹配运行的完整结果（B2-3）。

    `items` 保持与旧 `run_matching` 返回的 `list[MatchResultItem]` 一致（学生端契约不变），
    额外带出耗时、单岗位失败与落库计数，供端点/日志/管理端明细使用。

    `fallback`（2026-10-24）：本轮是否降级、走的哪一级
    （`relaxed_distance` / `rule_only` / `catalog`；None = 主路径正常命中）。
    """

    items: list[MatchResultItem] = field(default_factory=list)
    failures: list[dict[str, Any]] = field(default_factory=list)
    duration_ms: int = 0
    records_saved: int = 0
    records_failed: int = 0
    records_replaced: int = 0
    fallback: str | None = None
    #: 严格模式下两侧画像量程不一致 → 本轮被拒绝（items 为空），见 `message`
    scale_mismatch: bool = False
    message: str | None = None


async def run_matching(
    user_id: int,
    snapshot: ProfileSnapshot,
    top_k: int = 10,
    max_distance: float = 0.5,
    db: AsyncSession | None = None,
) -> MatchRunOutcome:
    """执行人岗匹配并把明细落库（B2-3）。

    匹配本身仍然是只读计算；落库写在调用方事务里（端点随后 commit，
    与 `profile_snapshots.matched_at` 同事务），**同一快照覆盖上一轮明细**。

    ⚠️ 2026-10-24 起：主路径零命中会**按三级兜底降级**（见
    `job_matcher.match_user_to_jobs_with_fallback` 的模块注释），
    兜底结果同样落库、并在 `analysis.fallback` 标记来源 ——
    学生端不再出现"0 个匹配且不知道为什么"。

    Args:
        user_id: 用户 ID。
        snapshot: 快照对象（含冻结 embedding + 六维分数）。
        top_k: 返回匹配数量上限。
        max_distance: 最大余弦距离阈值。
        db: session；传 None 则只算不落库（测试/纯计算场景）。

    Returns:
        `MatchRunOutcome`。
    """
    started = time.perf_counter()
    try:
        raw, failures, fallback = await match_user_to_jobs_with_fallback(
            user_id=user_id,
            snapshot=snapshot,
            top_k=top_k,
            max_distance=max_distance,
            session=db,
        )
    except ScaleMismatchError as exc:
        # 严格模式（`MATCHING_STRICT_SCALE=true`，默认开）：新旧量程混算的结论不可比，
        # 宁可不出结果，也不能给一份"看起来正常"的错误分数。
        logger.warning(
            "匹配被拒绝：画像量程不一致 | user_id={} | snapshot_id={} | user_version={} | "
            "job_version={}",
            user_id,
            snapshot.id,
            exc.user_version,
            exc.job_version,
        )
        return MatchRunOutcome(
            duration_ms=int((time.perf_counter() - started) * 1000),
            scale_mismatch=True,
            message=(
                "学生画像与岗位画像的评分量表版本不一致（旧 1–5 分 vs 新 1–10 分），"
                "分数不可比。请重新生成画像快照后再匹配。"
            ),
        )
    duration_ms = int((time.perf_counter() - started) * 1000)

    items = [
        MatchResultItem(
            job_profile_id=r["job_profile_id"],
            match_score=r["match_score"],
            distance=r["distance"],
            analysis=MatchAnalysis(**r["analysis"]),
            job_title=r.get("job_title"),
            category_title=r.get("category_title"),
            specialty_title=r.get("specialty_title"),
            path=list(r.get("path") or []),
        )
        for r in raw
    ]

    outcome = MatchRunOutcome(
        items=items,
        failures=failures,
        duration_ms=duration_ms,
        fallback=fallback,
    )
    if fallback:
        logger.warning(
            "匹配走了兜底 | user_id={} | snapshot_id={} | level={} | results={}",
            user_id,
            snapshot.id,
            fallback,
            len(items),
        )

    if db is None:
        logger.warning(
            "run_matching 未传 session，匹配明细不落库 | user_id={} | snapshot_id={}",
            user_id,
            snapshot.id,
        )
        return outcome

    stats = await save_match_run(
        db,
        snapshot_id=snapshot.id,
        results=raw,
        failures=failures,
        duration_ms=duration_ms,
    )
    outcome.records_saved = stats["saved"]
    outcome.records_failed = stats["failed"]
    outcome.records_replaced = stats["replaced"]
    return outcome
