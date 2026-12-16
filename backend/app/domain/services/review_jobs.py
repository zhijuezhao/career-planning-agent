"""审批入库的后台作业（避免"点通过 → 30 秒超时 → 再点一次"的雪崩）。

背景（2026-12-15 真机事故）：`POST /collect/staging/approve` 以前是在请求里同步跑
"LLM 抽取 + 向量化 + 角色聚合"，一批 20 多条实测 290~350 秒。前端 30 秒就超时，
报"连不上后端"；用户以为没生效又点了一次，于是同一批数据被 3 个请求同时跑，
后端被 LLM 调用拖到 /health 都要 60 秒才回，看起来像服务挂了。

做法：
1. 请求立刻返回一个 `job_id`（不阻塞浏览器）；
2. 真正的工作放到 `asyncio.create_task` 里，用**独立 session**跑；
3. **单飞**：同一时间只允许一个入库作业，第二次点直接拿到"当前那个"的进度，
   不会重复入库；
4. 前端每 2 秒轮询一次进度，把"已入库 X 条"显示出来。
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from loguru import logger

from app.config import get_settings
from app.domain.services import collect_service
from app.infrastructure.database import async_session_factory

#: 最多留多少个历史作业（纯内存，重启即清；只用于进度展示）。
MAX_JOBS = 30


@dataclass
class ReviewJob:
    id: str
    ids: list[int] = field(default_factory=list)
    manual: bool = True
    state: str = "running"  # running / done / failed
    accepted: int = 0
    rejected: int = 0
    skipped: int = 0
    flagged: int = 0
    raw_written: int = 0
    # 入库后仍不够 5 条的岗位组：`[{"title": "会计", "have": 3, "need": 2}]`。
    # 用户 2026-12-16："不够就反馈给采集端，继续补" —— 这就是给前端的反馈，
    # 让人一眼看到"还差什么、差几条"，而不是只看到"通过 20 条、画像 0 个"。
    shortages: list[dict[str, Any]] = field(default_factory=list)
    #: 缺口自动补采任务（`approve_staging` 建好的 `AgentTask.id`）；提交后由这里启动
    followup_task_id: int | None = None
    message: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    @property
    def total(self) -> int:
        return len(self.ids)

    @property
    def elapsed(self) -> float:
        return round((self.finished_at or time.time()) - self.started_at, 1)

    def as_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.id,
            "state": self.state,
            "total": self.total,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "skipped": self.skipped,
            "flagged": self.flagged,
            "raw_written": self.raw_written,
            "shortages": list(self.shortages),
            "followup_task_id": self.followup_task_id,
            "message": self.message,
            "elapsed": self.elapsed,
        }


_JOBS: dict[str, ReviewJob] = {}
_RUNNING: ReviewJob | None = None
_TASK: asyncio.Task | None = None


def get_job(job_id: str) -> ReviewJob | None:
    return _JOBS.get(job_id)


def current_job() -> ReviewJob | None:
    """正在跑的作业（没有就是 None）。"""
    return _RUNNING if _RUNNING and _RUNNING.state == "running" else None


def start_or_current(ids: list[int], *, manual: bool = True) -> tuple[ReviewJob, bool]:
    """提交一批入库；已有作业在跑时返回它本身（`started=False`）。

    返回 `(job, started)`：`started=False` 表示这次没启动新作业，前端应展示当前进度，
    等它跑完再刷新——这是防止"重复点导致重复入库"的关键。
    """
    global _RUNNING, _TASK
    running = current_job()
    if running is not None:
        return running, False

    job = ReviewJob(id=uuid4().hex[:10], ids=list(ids), manual=manual)
    _JOBS[job.id] = job
    _prune()
    _RUNNING = job
    _TASK = asyncio.create_task(_run(job))
    return job, True


async def _run(job: ReviewJob) -> None:
    global _RUNNING
    timeout_s = max(60, int(getattr(get_settings(), "review_job_timeout_s", 1800) or 1800))
    try:
        try:
            async with async_session_factory() as session:
                stats = await asyncio.wait_for(
                    collect_service.approve_staging(session, job.ids, manual=job.manual),
                    timeout=timeout_s,
                )
                await session.commit()
        except asyncio.TimeoutError:
            # 硬超时兜底：LLM 卡住时不能占着"单飞"名额不放（否则后续所有审批都被挡住，
            # 前端一直显示"上一批还在入库"，看起来就是永远卡着）。
            # session 已回滚，样本还是 staged，可以重新点通过。
            job.state = "failed"
            job.message = f"入库超时（超过 {timeout_s}s），已回滚，样本仍是待审状态，可重新点通过"
            logger.warning("审批入库作业超时 | job={} | timeout={}s", job.id, timeout_s)
            return
        job.accepted = int(stats.get("accepted", 0))
        job.rejected = int(stats.get("rejected", 0))
        job.skipped = int(stats.get("skipped", 0))
        job.flagged = int(stats.get("flagged", 0))
        job.raw_written = int(stats.get("raw_written", 0))
        job.shortages = list(stats.get("shortages") or [])
        followup_id = stats.get("followup_task_id")
        job.followup_task_id = int(followup_id) if followup_id else None
        job.state = "done"
        job.message = f"通过 {job.accepted} 条，入库 {job.raw_written} 条"
        if job.followup_task_id:
            job.message += f"；还差 {len(job.shortages)} 个岗位未凑满，已自动建补采任务 #{job.followup_task_id}"
        if job.followup_task_id:
            # 任务已经 commit 过（上面），这里启动它跑采集
            from app.domain.services import agent_task_service

            agent_task_service.schedule_task_run(job.followup_task_id)
        logger.info(
            "审批入库作业完成 | job={} | accepted={} | raw_written={} | followup={} | 耗时={:.1f}s",
            job.id,
            job.accepted,
            job.raw_written,
            job.followup_task_id,
            job.elapsed,
        )
    except asyncio.CancelledError:
        job.state = "failed"
        job.message = "作业被取消（服务重启？）"
        raise
    except Exception as exc:  # noqa: BLE001 - 作业失败要落到前端，而不是只写日志
        job.state = "failed"
        job.message = f"入库失败：{str(exc)[:200]}"
        logger.exception("审批入库作业失败 | job={} | error={}", job.id, exc)
    finally:
        job.finished_at = time.time()
        if _RUNNING is job:
            _RUNNING = None


def _prune() -> None:
    if len(_JOBS) <= MAX_JOBS:
        return
    finished = sorted(
        (j for j in _JOBS.values() if j.state != "running"),
        key=lambda j: j.finished_at or 0,
    )
    for stale in finished[: len(_JOBS) - MAX_JOBS]:
        _JOBS.pop(stale.id, None)


def reset_for_tests() -> None:
    """单测用：清掉内存里的作业状态。"""
    global _RUNNING, _TASK
    _JOBS.clear()
    _RUNNING = None
    _TASK = None


__all__ = ["ReviewJob", "current_job", "get_job", "reset_for_tests", "start_or_current"]
