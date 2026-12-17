"""岗位采集工作流（F2）：目标 → 适配器 → 闸门 → collect_staging。"""

from __future__ import annotations

import hashlib
import time
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import get_settings
from app.core.dedup_keys import normalise_title
from app.core.job_agent.collect import adapters  # noqa: F401 - 触发注册
from app.core.job_agent.collect.adapters.registry import get_source
from app.core.job_agent.collect.gates import screen
from app.core.job_agent.collect.types import CollectTarget, RawJobRow
from app.core.job_agent.tasks.cancel_flags import TaskCancelled, ensure_running
from app.core.job_agent.tasks.context import TaskContext
from app.core.job_agent.tasks.registry import register_task
from app.domain.models.collect import CollectStaging, JobFamily
from app.domain.services import collect_service
from app.domain.services.profile_quota_service import (
    build_fill_targets,
    shortage_report,
    staging_row_to_pool_row,
)


def _dedup_key(row: RawJobRow) -> str:
    return hashlib.sha256(f"{row.source_url}|{row.title}".encode()).hexdigest()[:64]


@register_task("job_collect")
class JobCollectWorkflow:
    def __init__(self, ctx: TaskContext):
        self.ctx = ctx

    async def _targets(self) -> list[CollectTarget]:
        settings = get_settings()
        task = self.ctx.task
        payload: dict[str, Any] = task.input or {}
        targets: list[CollectTarget] = []
        family_ids = payload.get("family_ids") or []
        if family_ids:
            rows = list(
                (
                    await self.ctx.session.execute(
                        select(JobFamily).where(
                            JobFamily.id.in_(family_ids),
                            JobFamily.is_active.is_(True),
                            JobFamily.status == "approved",
                            # 岗位树：只有 level=2 的细分族是采集目标，大类只是文件夹
                            JobFamily.level == 2,
                        )
                    )
                ).scalars()
            )
            for row in rows:
                targets.append(
                    CollectTarget(
                        task_id=task.id,
                        industry_code=row.industry_code,
                        family_id=row.id,
                        title=row.title,
                        aliases=list(row.aliases or []),
                        city=payload.get("city") or "全国",
                        max_items=int(payload.get("max_items") or settings.collect_max_items_per_task),
                        max_pages=int(payload.get("max_pages") or settings.collect_max_pages),
                    )
                )
        for title in payload.get("titles") or []:
            text = str(title).strip()
            if text:
                targets.append(
                    CollectTarget(
                        task_id=task.id,
                        industry_code=task.industry_code or payload.get("industry_code") or "",
                        title=text,
                        city=payload.get("city") or "全国",
                        max_items=int(payload.get("max_items") or settings.collect_max_items_per_task),
                        max_pages=int(payload.get("max_pages") or settings.collect_max_pages),
                    )
                )
        return targets

    async def run(self) -> None:
        settings = get_settings()
        payload: dict[str, Any] = self.ctx.task.input or {}
        # 自动入库：采集完直接进统一管线，不等人工审核（管理端「采集并入库」按钮）。
        auto_ingest = bool(payload.get("auto_approve") or payload.get("auto_ingest"))
        async with self.ctx.step("load_targets", "加载采集目标"):
            targets = await self._targets()
            self.ctx.stats["targets"] = len(targets)
            if not targets:
                raise ValueError("没有可采集目标：请传入已通过岗位族 family_ids 或 titles")

        adapter_name = self.ctx.task.adapter or "shixiseng"
        adapter = get_source(adapter_name)
        # 同一岗位可能被多个目标（岗位族 / 关键词）抓回来；
        # collect_staging 上有 (task_id, source_url) 唯一约束，重复插入会整批失败，
        # 所以先记已存在的 url，再用 ON CONFLICT DO NOTHING 兜底。
        seen: set[str] = set(
            (
                await self.ctx.session.execute(
                    select(CollectStaging.source_url).where(
                        CollectStaging.task_id == self.ctx.task.id
                    )
                )
            ).scalars()
        )
        # 多目标叠加最容易失控：每个目标都合规，加在一起能跑几个小时。
        # 这里给整任务一个总时间预算，用尽即停在"目标之间"的安全点，
        # 已采到的样本照常进入后续流程，并在 stats 里写明为什么停。
        budget_s = int(getattr(settings, "collect_task_time_budget_s", 0) or 0)
        started_at = time.monotonic()
        stop_reason: str | None = None
        counters = {"collected": 0, "staged": 0, "rejected": 0, "duplicated": 0, "targets_done": 0}
        quota: dict[str, Any] = {"enabled": False}

        async with self.ctx.step("fetch_and_stage", "抓取与暂存"):
            for target in targets:
                if budget_s and time.monotonic() - started_at > budget_s:
                    stop_reason = f"采集时间预算 {budget_s}s 用尽"
                    logger.warning(
                        "Collect task budget exhausted | task={} | handled={}/{} | elapsed={:.0f}s",
                        self.ctx.task.id,
                        counters["targets_done"],
                        len(targets),
                        time.monotonic() - started_at,
                    )
                    break
                ensure_running(self.ctx.task.id, "采集目标开始前")
                try:
                    await self._fetch_and_stage(adapter, target, seen, counters)
                except TaskCancelled:
                    raise
                except Exception as exc:  # noqa: BLE001 - 平台拦截/适配器异常不该让整任务崩
                    # 风控、登录失效、接口报错都在这里：已采到的样本照样进后续流程，
                    # 任务带着原因收尾（而不是 failed 丢掉"还采了多少条"的信息）。
                    stop_reason = f"采集中断（{type(exc).__name__}）：{str(exc)[:120]}"
                    logger.warning(
                        "Collect target interrupted | task={} | title={} | error={}",
                        self.ctx.task.id,
                        target.title,
                        exc,
                    )
                    break

        # ── 配额补采（2026-12-16）：不够就回头补，差几条补几条 ──────────────────
        # 画像要攒够 `aggregate_min_postings` 条才生成。原逻辑只是"不生成、留在池子里等"，
        # 结果就是无限期空着。这里改成：一轮采完立刻算缺口，按缺口再采，直到凑满或触上限。
        if counters["targets_done"] and not (budget_s and time.monotonic() - started_at > budget_s):
            quota = await self._fill_quota(
                adapter, seen, counters, started_at, budget_s, payload, targets
            )
            if quota.get("stop_reason") and not stop_reason:
                stop_reason = quota["stop_reason"]

        self.ctx.stats.update(
            {
                "adapter": adapter_name,
                "collected": counters["collected"],
                "staged": counters["staged"],
                "rejected": counters["rejected"],
                "duplicated": counters["duplicated"],
                "auto_ingest": auto_ingest,
                "targets_done": counters["targets_done"],
                **({"stop_reason": stop_reason} if stop_reason else {}),
                "quota": quota,
                "thresholds": {
                    "min_description_chars": settings.collect_min_description_chars,
                    "max_items": max((target.max_items for target in targets), default=0),
                    "time_budget_s": budget_s,
                    "min_postings": int(getattr(settings, "aggregate_min_postings", 5) or 5),
                },
            }
        )

        if not counters["staged"]:
            # 一条都没过闸门：没有待审样本，任务直接收尾，不该挂成「待审批」。
            self.ctx.needs_review = False
            return

        if not auto_ingest:
            self.ctx.needs_review = True
            return

        async with self.ctx.step("pipeline", "自动入库（跳过人工审核）"):
            ids = list(
                (
                    await self.ctx.session.execute(
                        select(CollectStaging.id).where(
                            CollectStaging.task_id == self.ctx.task.id,
                            CollectStaging.status == "staged",
                        )
                    )
                ).scalars()
            )
            stats = await collect_service.approve_staging(self.ctx.session, ids, source="collect")
            self.ctx.stats["pipeline"] = stats
            logger.info("Auto ingest pipeline | task={} | {}", self.ctx.task.id, stats)
        self.ctx.needs_review = False

    # ── 采集与暂存（原始目标与补采目标共用同一条路径）──────────────────────────
    async def _fetch_and_stage(
        self,
        adapter: Any,
        target: CollectTarget,
        seen: set[str],
        counters: dict[str, int],
    ) -> None:
        rows = await adapter.fetch(target)
        counters["targets_done"] += 1
        # 采集线程可能刚被取消：这时返回的行一律不许落库（S5 验收里取消后仍写了 15 条）。
        ensure_running(self.ctx.task.id, "采集结果写入前")
        counters["collected"] += len(rows)
        pending: list[dict[str, Any]] = []
        for row in rows:
            if row.source_url in seen:
                counters["duplicated"] += 1
                continue
            seen.add(row.source_url)
            ok, code, reason = screen(row)
            pending.append(
                {
                    "task_id": self.ctx.task.id,
                    "source_url": row.source_url,
                    "source_domain": row.source_domain,
                    "family_id": target.family_id,
                    "title": row.title,
                    "company": row.company,
                    "city": row.city,
                    "salary": row.salary,
                    "salary_min_monthly": row.salary_min_monthly,
                    "salary_max_monthly": row.salary_max_monthly,
                    "industry": row.industry,
                    "industry_code": row.industry_code,
                    "description": row.description,
                    "requirements": row.requirements,
                    "posted_at": row.posted_at,
                    "expire_at": row.expire_at,
                    "employment_type": row.employment_type,
                    "raw_payload": row.raw_payload,
                    "dedup_key": _dedup_key(row),
                    "status": "staged" if ok else "rejected",
                    "reject_code": code,
                    "reject_reason": reason,
                }
            )
        # 批量写入：原来每行一条 INSERT（一页 15~30 条 = 15~30 次往返），改成
        # 每 200 行一次多值 INSERT ... ON CONFLICT DO NOTHING RETURNING status。
        # 只统计真正插入的行：冲突跳过的记 duplicated，语义与逐条 rowcount 一致。
        for start in range(0, len(pending), 200):
            chunk = pending[start : start + 200]
            stmt = (
                pg_insert(CollectStaging)
                .values(chunk)
                .on_conflict_do_nothing(index_elements=["task_id", "source_url"])
                .returning(CollectStaging.status)
            )
            inserted = list((await self.ctx.session.execute(stmt)).scalars())
            counters["duplicated"] += len(chunk) - len(inserted)
            for status in inserted:
                if status == "staged":
                    counters["staged"] += 1
                else:
                    counters["rejected"] += 1
        await self.ctx.session.flush()
        logger.info(
            "Collect target done | task={} | title={} | rows={}",
            self.ctx.task.id,
            target.title,
            len(rows),
        )

    # ── 配额补采 ──────────────────────────────────────────────────────────────
    async def _task_title_keys(self, original_targets: list[CollectTarget]) -> set[str]:
        """本任务相关的 `title_key`：原始目标（岗位族/关键词）+ 实际已落暂存的岗位名。

        为什么要带上已采到的岗位名：岗位族叫「AI 应用开发」，采回来的标题却是
        「AI 应用开发工程师」，只拿目标名去算缺口会一条都对不上 → 误判成"已凑满"、
        永远不补。补采范围也只限这个集合：全库缺口可能几十组，一次全补会烧掉额度。
        """
        titles = [target.title for target in original_targets if target.title]
        result = await self.ctx.session.execute(
            select(CollectStaging.title, CollectStaging.family_id).where(
                CollectStaging.task_id == self.ctx.task.id,
                CollectStaging.title.is_not(None),
            )
        )
        staging_rows = result.all()
        titles += [title for title, _fid in staging_rows if title]
        # 岗位二级树：采的是细分岗位族时，缺口按**岗位族名**分组——
        # 所以把目标/暂存行归属的族名也加进过滤集合，否则族名不在里面会漏算。
        family_ids = {
            int(fid)
            for fid in ([getattr(t, "family_id", None) for t in original_targets] + [fid for _t, fid in staging_rows])
            if fid is not None
        }
        if family_ids:
            fam_rows = await self.ctx.session.execute(
                select(JobFamily.title_key).where(JobFamily.id.in_(family_ids))
            )
            titles += [str(key) for key in fam_rows.scalars().all() if key]
        cleaned = [str(title).strip() for title in titles if str(title).strip()]
        if not cleaned:
            return set()
        return {normalise_title(title) for title in dict.fromkeys(cleaned)}

    async def _pending_pool_rows(self) -> list[dict[str, Any]]:
        """本任务暂存里还没入库的样本（算作"已凑到"，否则每轮都把自己刚采的漏掉）。"""
        result = await self.ctx.session.execute(
            select(CollectStaging).where(
                CollectStaging.task_id == self.ctx.task.id,
                CollectStaging.status == "staged",
            )
        )
        return [staging_row_to_pool_row(row) for row in result.scalars().all()]

    async def _fill_quota(
        self,
        adapter: Any,
        seen: set[str],
        counters: dict[str, int],
        started_at: float,
        budget_s: int,
        payload: dict[str, Any],
        original_targets: list[CollectTarget],
    ) -> dict[str, Any]:
        settings = get_settings()
        if not bool(getattr(settings, "collect_quota_fill_enabled", True)):
            return {"enabled": False}

        min_postings = int(getattr(settings, "aggregate_min_postings", 5) or 5)
        max_rounds = max(1, int(getattr(settings, "collect_quota_max_rounds", 3) or 3))
        city = str(payload.get("city") or "全国")
        industry_code = self.ctx.task.industry_code or str(payload.get("industry_code") or "")
        # 补采范围只限"本任务碰过的岗位"：全库缺口可能几十组，一次全补会烧掉当天额度。
        title_keys = await self._task_title_keys(original_targets)
        # 剩余预算不够养一个目标就不起了：一个浏览器目标最长可跑 600s，
        # 不设这道闸的话任务会远远超出总预算，看起来就是"卡住了"。
        min_remaining = max(30, int(budget_s * 0.15)) if budget_s else 0

        def _budget_left() -> float:
            return (budget_s - (time.monotonic() - started_at)) if budget_s else float("inf")

        rounds: list[dict[str, Any]] = []
        stop_reason = "max_rounds"
        blocked: set[str] = set()
        last_report: dict[str, Any] = {}

        async with self.ctx.step("quota_fill", "按缺口补采到凑满"):
            for round_no in range(1, max_rounds + 1):
                ensure_running(self.ctx.task.id, "补采开始前")
                if _budget_left() <= min_remaining:
                    stop_reason = f"采集时间预算 {budget_s}s 用尽"
                    break
                last_report = await shortage_report(
                    self.ctx.session,
                    min_postings=min_postings,
                    pending_rows=await self._pending_pool_rows(),
                    titles=title_keys or None,
                )
                if last_report["shortage_count"] == 0:
                    stop_reason = "filled"
                    break
                fill_targets = build_fill_targets(
                    last_report,
                    task_id=self.ctx.task.id,
                    industry_code=industry_code,
                    city=city,
                    exclude_title_keys=blocked,
                )
                if not fill_targets:
                    stop_reason = "no_targets_left"
                    break

                before = counters["staged"]
                budget_exhausted = False
                interrupted: str | None = None
                for target in fill_targets:
                    ensure_running(self.ctx.task.id, "补采目标开始前")
                    if _budget_left() <= min_remaining:
                        budget_exhausted = True
                        break
                    try:
                        await self._fetch_and_stage(adapter, target, seen, counters)
                    except TaskCancelled:
                        raise
                    except Exception as exc:  # noqa: BLE001 - 风控/登录失效/接口报错
                        interrupted = f"{type(exc).__name__}: {str(exc)[:120]}"
                        logger.warning(
                            "Quota fill target interrupted | task={} | title={} | error={}",
                            self.ctx.task.id,
                            target.title,
                            exc,
                        )
                        break
                gained = counters["staged"] - before
                rounds.append(
                    {
                        "round": round_no,
                        "targets": [target.title for target in fill_targets],
                        "gained": gained,
                        "shortage_before": last_report["total_need"],
                    }
                )
                logger.info(
                    "Quota fill round | task={} | round={} | targets={} | gained={} | need_before={}",
                    self.ctx.task.id,
                    round_no,
                    len(fill_targets),
                    gained,
                    last_report["total_need"],
                )
                if interrupted:
                    stop_reason = f"补采被中断（{interrupted}）"
                    break
                if budget_exhausted:
                    stop_reason = f"采集时间预算 {budget_s}s 用尽"
                    break
                if gained <= 0:
                    # 这一轮一条新样本都没捞到：说明这些关键词在平台上已经采空，
                    # 再翻下去只是同页面反复请求 —— 记下来停手，别把额度耗成风控。
                    stop_reason = "no_gain"
                    break

            # 收尾重算一次：循环里的报告是"每轮开始前"的快照，最后一轮补进来的样本
            # 不算进去，管理端看到的就会是旧缺口（差 3 条，其实已经差 1 条了）。
            try:
                last_report = await shortage_report(
                    self.ctx.session,
                    min_postings=min_postings,
                    pending_rows=await self._pending_pool_rows(),
                    titles=title_keys or None,
                )
            except Exception as exc:  # noqa: BLE001 - 算不出缺口不该让采集任务失败
                logger.warning(
                    "Quota shortage recount failed | task={} | error={}",
                    self.ctx.task.id,
                    exc,
                )

        return {
            "enabled": True,
            "min_postings": min_postings,
            "rounds": rounds,
            "shortages": [
                {"title": item["title"], "have": item["have"], "need": item["need"]}
                for item in (last_report.get("groups") or [])
                if int(item.get("need") or 0) > 0
            ],
            "ready_count": last_report.get("ready_count", 0),
            "stop_reason": stop_reason,
        }


__all__ = ["JobCollectWorkflow"]
