"""匹配明细的落库与查询（B2-3）。

落库策略：**同一快照覆盖**（先删旧行再插新行）。理由：
- 学生端可以反复点「开始匹配」，若每次追加，明细表会迅速膨胀且页面看到的会混着多次运行；
- 覆盖后「快照的最新匹配结果」语义清晰，且与 `profile_snapshots.matched_at`（最后一次匹配完成标记）一致。
"""

from __future__ import annotations

from typing import Any

from loguru import logger
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dimensions.rubrics import RUBRIC_VERSION
from app.domain.models.job import JobProfile
from app.domain.models.match_record import JobMatchRecord


async def save_match_run(
    session: AsyncSession,
    *,
    snapshot_id: int,
    results: list[dict[str, Any]],
    failures: list[dict[str, Any]] | None = None,
    duration_ms: int | None = None,
) -> dict[str, int]:
    """把一次匹配运行落库（覆盖该快照的旧明细）。

    Args:
        session: 调用方事务（不在此 commit；由端点统一提交）。
        snapshot_id: 画像快照 ID。
        results: `[{job_profile_id, match_score, distance, analysis}, ...]`，已按分数倒序。
        failures: `[{job_profile_id, error}, ...]` 单岗位打分失败的行。
        duration_ms: 本次运行耗时。

    Returns:
        `{"replaced": 旧行数, "saved": 成功行数, "failed": 失败行数}`
    """
    removed = (
        await session.execute(
            delete(JobMatchRecord).where(JobMatchRecord.profile_snapshot_id == snapshot_id)
        )
    ).rowcount or 0

    saved = 0
    for index, item in enumerate(results, start=1):
        session.add(
            JobMatchRecord(
                profile_snapshot_id=snapshot_id,
                job_profile_id=int(item["job_profile_id"]),
                rank=index,
                score=item.get("match_score"),
                distance=item.get("distance"),
                status="success",
                duration_ms=duration_ms,
                analysis=item.get("analysis"),
                # 2026-10-25：记录本次匹配用的量表版本；历史行保持 NULL（旧 1–5 口径），
                # **不改写**历史结论（评审 R5）。
                rubric_version=RUBRIC_VERSION,
            )
        )
        saved += 1

    failed = 0
    for failure in failures or []:
        session.add(
            JobMatchRecord(
                profile_snapshot_id=snapshot_id,
                job_profile_id=int(failure["job_profile_id"]),
                rank=0,  # 打分失败不参与排名
                score=None,
                distance=None,
                status="failed",
                duration_ms=duration_ms,
                analysis={"error": failure.get("error")},
                rubric_version=RUBRIC_VERSION,
            )
        )
        failed += 1

    await session.flush()
    logger.info(
        "匹配明细已落库 | snapshot_id={} | saved={} | failed={} | replaced={} | duration_ms={}",
        snapshot_id,
        saved,
        failed,
        removed,
        duration_ms,
    )
    return {"replaced": removed, "saved": saved, "failed": failed}


async def get_snapshot_match_records(
    session: AsyncSession,
    *,
    snapshot_id: int,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """读**某次快照**的匹配明细（只读，**不会触发匹配**）。

    给「我的匹配结果」这类 0 token 工作流用：走一遍 `run_matching` 既慢又会覆盖数据，
    而学生只是想看看上一次匹配的结果。

    过滤掉 `status != "success"` 的行（打分失败的行 `rank=0`、`score` 为空，
    混进榜里只会让排名看起来错乱）。

    Returns:
        按 `rank` 升序的 `[{rank, score, job_id, title, fallback}, ...]`（最多 ``limit`` 条）。
        `fallback` 非空表示这行是**降级匹配**产出的（见 `job_matcher` 的兜底说明）。
    """
    stmt = (
        select(JobMatchRecord, JobProfile)
        .join(JobProfile, JobProfile.id == JobMatchRecord.job_profile_id)
        .where(
            JobMatchRecord.profile_snapshot_id == snapshot_id,
            JobMatchRecord.status == "success",
        )
        .order_by(JobMatchRecord.rank.asc(), JobMatchRecord.id.asc())
        .limit(max(1, int(limit)))
    )
    rows = (await session.execute(stmt)).all()
    return [
        {
            "rank": int(record.rank),
            "score": record.score,
            "job_id": int(job.id),
            "title": job.title,
            # 2026-10-24：兜底产出的行同样落库（`status='success'`），
            # 用它把"这是降级结果"透出去，避免学生把参考岗当成匹配结论。
            "fallback": (
                (record.analysis or {}).get("fallback")
                if isinstance(record.analysis, dict)
                else None
            ),
        }
        for record, job in rows
    ]


__all__ = ["get_snapshot_match_records", "save_match_run"]
