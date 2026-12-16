"""画像配额：算"还差几条"，并把缺口翻译成补采目标。

为什么需要本模块（用户 2026-12-16 的硬要求）：

> 我要的是自动凑够五条，不够就反馈给采集端，继续补，差几条补几条，凑够五条为止，不要空着。

画像只在攒够 `aggregate_min_postings`（默认 5）条真实招聘后才生成，不足的组
留在 `job_raw_data` 里等下次 —— 但"等"必须有人主动去补，否则就是无限期空着。
于是有了这套闭环：

    采集 → 闸门 → 暂存 → 算缺口 → 按缺口再采 → …… → 凑满才聚合

本模块只做**读取 + 纯计算**：不写库、不调 LLM、不抓网络。
真正的抓取与落库仍由 `JobCollectWorkflow` 负责，它拿这里算出的目标去补。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from loguru import logger
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.job_agent.aggregate import display_title, group_raw_rows
from app.core.job_agent.collect.types import CollectTarget
from app.core.job_agent.family_match import build_family_index, group_family_id
from app.domain.models.job import JobRawData

__all__ = [
    "build_fill_targets",
    "collect_pool_rows",
    "shortage_report",
    "staging_row_to_pool_row",
]


async def load_family_index_safe(session: AsyncSession) -> dict:
    """读全量细分族索引；读失败（表还没迁移/测试空会话）就退化成空索引，不影响算缺口。"""
    from app.domain.services.job_industry_service import load_family_index

    try:
        return await load_family_index(session)
    except Exception as exc:  # noqa: BLE001 - 归口是增强，不该让配额计算崩
        logger.warning("Load family index failed, fallback to title grouping | error={}", exc)
        return build_family_index([])


def staging_row_to_pool_row(row: Any) -> dict[str, Any]:
    """把一条待审样本转成聚合层能读的行（用于"入库前先算会不会凑满"）。

    抽样口径刻意与 `JobRawData` 一致：只取聚合真正读得到的字段。
    这样"暂存里 2 条 + 库里 3 条 = 5 条"这种跨来源计数才准。
    """
    payload = row.raw_payload if isinstance(row.raw_payload, dict) else {}
    return {
        "title": row.title,
        "company": row.company,
        "city": row.city,
        "salary": row.salary,
        "industry": row.industry,
        "description": row.description,
        "requirements": row.requirements,
        "payload": payload,
        "source_url": row.source_url,
        # 岗位树：暂存行归属的细分族（采样里带着它，缺口才能按族算）
        "family_id": getattr(row, "family_id", None),
    }


async def collect_pool_rows(
    session: AsyncSession,
    *,
    pending_rows: Iterable[dict[str, Any]] | None = None,
    titles: set[str] | None = None,
    family_index: dict | None = None,
) -> list[dict[str, Any]]:
    """拼出"这个池子里现在有多少条可用招聘"。

    Args:
        session: 数据库会话。
        pending_rows: 还没入库的样本（本任务暂存里的 `staged` 行），按聚合层 dict 传入。
            它们**算作已凑到**，否则每轮都会把自己刚采的那几条漏掉、永远显示差 5 条。
        titles: 只统计这些 `title_key`（本次任务相关的岗位族），None = 全库。

    过期（`expire_at` 已过）与被停用的行不计入 —— 拿半年前的岗位凑数，
    合出来的画像会偏，而且"凑满"是假象。
    """
    now = datetime.now(timezone.utc)
    result = await session.execute(
        select(JobRawData)
        .where(JobRawData.is_active.is_(True))
        .where(or_(JobRawData.expire_at.is_(None), JobRawData.expire_at > now))
        .order_by(JobRawData.id)
    )
    rows: list[dict[str, Any]] = [
        {
            "title": row.title,
            "company": row.company,
            "city": row.city,
            "salary": row.salary,
            "industry": row.industry,
            "description": row.description,
            "requirements": row.requirements,
            "payload": row.payload or {},
            "source_url": row.source_url,
            "family_id": row.family_id,
        }
        for row in result.scalars().all()
    ]
    rows.extend(dict(item) for item in (pending_rows or []))
    if titles is not None:
        if family_index is None:
            family_index = await load_family_index_safe(session)
        rows = group_filter(rows, titles, family_index=family_index)
    return rows


def group_filter(
    rows: list[dict[str, Any]],
    titles: set[str],
    *,
    family_index: dict | None = None,
) -> list[dict[str, Any]]:
    """按 `title_key` 过滤（分组要过一次 `assign_levels`，不能直接比 title）。

    带 `family_index` 时：岗位族名或原始岗位名任一命中都保留（与聚合过滤口径一致）。
    """
    if not titles:
        return rows
    groups = group_raw_rows(rows, titles=titles, family_index=family_index)
    kept: list[dict[str, Any]] = []
    for group_rows in groups.values():
        kept.extend(group_rows)
    return kept


async def shortage_report(
    session: AsyncSession,
    *,
    min_postings: int | None = None,
    pending_rows: Iterable[dict[str, Any]] | None = None,
    titles: set[str] | None = None,
) -> dict[str, Any]:
    """按 `(岗位名, 等级)` 算每组的 have / need。

    Returns::

        {
          "min_postings": 5,
          "groups": [{"title_key": "会计", "title": "会计", "level": "不限",
                      "have": 3, "need": 2}, ...],   # 按 need 降序
          "shortage_count": 1,      # 还差几条的组数
          "ready_count": 4,         # 已经够数的组数
          "total_need": 2           # 一共还要补几条
        }
    """
    settings = get_settings()
    threshold = int(
        min_postings
        if min_postings is not None
        else getattr(settings, "aggregate_min_postings", 5) or 5
    )
    threshold = max(1, threshold)

    family_index = await load_family_index_safe(session)
    rows = await collect_pool_rows(
        session, pending_rows=pending_rows, titles=titles, family_index=family_index
    )
    # 与聚合侧同一套分组规则（含小组合并 + 岗位族归口）：
    # 缺口必须和"聚合时看得见的分组"一一对应，否则会出现"缺口说够了、聚合却没做"或反过来。
    groups = group_raw_rows(
        rows, titles=titles, min_postings=threshold, family_index=family_index
    )
    items: list[dict[str, Any]] = []
    for (title_key, level), group_rows in sorted(groups.items()):
        if not group_rows:
            continue
        have = len(group_rows)
        family_id = group_family_id(group_rows)
        family = family_index["by_id"].get(family_id) if family_id is not None else None
        items.append(
            {
                "title_key": title_key,
                "title": display_title(group_rows) or title_key,
                "level": level,
                "have": have,
                "need": max(0, threshold - have),
                # 补采时保住归属：知道缺的是哪个细分族，下一轮补回来的仍归它
                "family_id": family_id,
                "aliases": list(family["aliases"]) if family else [],
            }
        )
    items.sort(key=lambda item: (-int(item["need"]), str(item["title"])))
    shortages = [item for item in items if item["need"] > 0]
    return {
        "min_postings": threshold,
        "groups": items,
        "shortage_count": len(shortages),
        "ready_count": len(items) - len(shortages),
        "total_need": sum(int(item["need"]) for item in shortages),
    }


def build_fill_targets(
    report: dict[str, Any],
    *,
    task_id: int,
    industry_code: str = "",
    city: str = "全国",
    max_targets: int | None = None,
    max_per_group: int | None = None,
    multiplier: int | None = None,
    max_pages: int = 2,
    exclude_title_keys: set[str] | None = None,
) -> list[CollectTarget]:
    """把缺口翻译成"去哪个关键词抓几条"的补采目标。

    三个上限缺一不可：
    * `max_targets` —— 全局缺口可能有几十组，一次全补会烧掉当天额度；
    * `max_per_group` —— 单组再多要也没意义（多出来的进了池子照样只是"够数"）；
    * `multiplier` —— 闸门会拒掉一部分、平台返回里也有重复，按 1:1 要必然补不满。
    """
    settings = get_settings()
    limit_targets = int(
        max_targets
        if max_targets is not None
        else getattr(settings, "collect_quota_max_targets", 8) or 8
    )
    limit_per_group = int(
        max_per_group
        if max_per_group is not None
        else getattr(settings, "collect_quota_max_per_group", 5) or 5
    )
    factor = int(
        multiplier
        if multiplier is not None
        else getattr(settings, "collect_quota_target_multiplier", 3) or 3
    )
    skip = exclude_title_keys or set()

    targets: list[CollectTarget] = []
    for item in report.get("groups") or []:
        need = int(item.get("need") or 0)
        if need <= 0:
            continue
        if item.get("title_key") in skip:
            continue
        want = min(need, max(1, limit_per_group)) * max(1, factor)
        targets.append(
            CollectTarget(
                task_id=task_id,
                industry_code=industry_code or "",
                title=str(item.get("title") or item.get("title_key") or "").strip(),
                # 缺口属于某个细分族时，把族 id 和别名带进补采目标：补回来的样本仍归这个族
                family_id=item.get("family_id"),
                aliases=list(item.get("aliases") or []),
                city=city or "全国",
                max_items=max(1, want),
                max_pages=max(1, max_pages),
            )
        )
        if len(targets) >= max(1, limit_targets):
            break
    return targets
