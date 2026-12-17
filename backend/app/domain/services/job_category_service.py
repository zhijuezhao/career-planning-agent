"""大类汇总画像（岗位二级树第二步，2026-12-16）。

用户确认的设计：每个细分岗位族各自凑够 5 条出「细分画像」；**大类本身也要有一份
汇总画像**——它不靠凑 5 条原始招聘，而是由手下子画像汇总而来：

* 技能：各子画像核心/加分技能按出现次数取并集（核心截前 20，加分截前 10）；
* 薪资：各子画像薪资区间取包络（最低下限 ~ 最高上限）与中位数区间；
* 方向：列出覆盖的细分方向及各自画像条数；
* 汇总文案：确定性拼装，不调 LLM —— 可复现、不烧额度、不编造；
  子画像变化（聚合产出/更新）后自动重算。

落库位置：`job_profiles` 一行 `node_type='category'`，`family_id` 指向大类岗位族；
子画像的 `parent_id` 指向这一行。大类画像**不写向量**（匹配只在细分层比）。
"""

from __future__ import annotations

import json
from collections import Counter
from statistics import median
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dedup_keys import normalise_title
from app.core.job_agent.family_match import resolve_family
from app.core.job_agent.levels import (
    LEVEL_UNLIMITED,
    normalise_level,
    salary_bounds,
)
from app.core.skills import BONUS_SKILL_LIMIT, CORE_SKILL_LIMIT
from app.domain.models.collect import JobFamily
from app.domain.models.job import JobProfile

__all__ = [
    "CATEGORY_ROLLUP_VERSION",
    "backfill_profile_family_ids",
    "rollup_categories",
    "summarize_category",
]

CATEGORY_ROLLUP_VERSION = "category_rollup/v1"


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _skills_of(profile: Any) -> tuple[list[str], list[str]]:
    """取一份子画像的技能：`hard_skills`（tags/bonus_tags 或纯数组）+ 综合卡核心技能。"""
    core: list[str] = []
    bonus: list[str] = []
    hard = _get(profile, "hard_skills")
    if isinstance(hard, dict):
        core.extend(str(t) for t in (hard.get("tags") or []) if str(t).strip())
        bonus.extend(str(t) for t in (hard.get("bonus_tags") or []) if str(t).strip())
    elif isinstance(hard, list):
        core.extend(str(t) for t in hard if str(t).strip())
    card = _get(profile, "aggregate_card")
    if isinstance(card, dict):
        core.extend(str(t) for t in (card.get("core_skills") or []) if str(t).strip())
        bonus.extend(str(t) for t in (card.get("bonus_skills") or []) if str(t).strip())
    return core, bonus


def _ranked_skills(pairs: list[list[str]], limit: int) -> list[str]:
    """多份画像的技能合并：大小写不敏感去重，按出现份数降序（同票保留首次出现写法）。"""
    counts: Counter[str] = Counter()
    display: dict[str, str] = {}
    order: list[str] = []
    for skills in pairs:
        seen_in_one: set[str] = set()
        for skill in skills:
            text = str(skill).strip()
            if not text:
                continue
            key = text.lower()
            if key in seen_in_one:
                continue  # 同一份画像里重复写多次只算一次
            seen_in_one.add(key)
            if key not in display:
                display[key] = text
                order.append(key)
            counts[key] += 1
    ranked = sorted(order, key=lambda k: (-counts[k], order.index(k)))
    return [display[k] for k in ranked[:limit]]


def _salary_range_of(profile: Any) -> tuple[int, int] | None:
    stats = _get(profile, "salary_stats")
    candidates: list[Any] = []
    if isinstance(stats, dict):
        candidates.extend([stats.get("median"), stats.get("envelope")])
    candidates.append(_get(profile, "salary_range"))
    for text in candidates:
        if not text:
            continue
        bounds = salary_bounds(str(text))
        if bounds:
            return bounds
    return None


def _render_range(low: int, high: int) -> str:
    return str(low) if low == high else f"{low}-{high}"


def summarize_category(category_title: str, child_profiles: list[Any]) -> dict[str, Any]:
    """纯函数：把一个大类下的子画像汇总成一份大类画像内容（不碰 DB、不调 LLM）。"""
    # 同一份画像（按 id）只算一次
    unique: dict[Any, Any] = {}
    for profile in child_profiles:
        pid = _get(profile, "id")
        unique.setdefault(pid if pid is not None else id(profile), profile)
    children = list(unique.values())

    core_pairs: list[list[str]] = []
    bonus_pairs: list[list[str]] = []
    for profile in children:
        core, bonus = _skills_of(profile)
        core_pairs.append(core)
        bonus_pairs.append(bonus)
    core_tags = _ranked_skills(core_pairs, CORE_SKILL_LIMIT)
    core_keys = {s.lower() for s in core_tags}
    bonus_tags = [
        s for s in _ranked_skills(bonus_pairs, BONUS_SKILL_LIMIT) if s.lower() not in core_keys
    ]

    # 方向 = 按岗位名归并的子画像（同一细分族的 初级/中级 合成一个方向）
    directions: dict[str, dict[str, Any]] = {}
    lows: list[int] = []
    highs: list[int] = []
    medians: list[int] = []
    posting_count = 0
    industries: Counter[str] = Counter()
    educations: Counter[str] = Counter()
    child_cards: list[dict[str, Any]] = []

    for profile in children:
        title = str(_get(profile, "title") or "").strip()
        key = str(_get(profile, "title_key") or normalise_title(title))
        level = str(_get(profile, "level") or LEVEL_UNLIMITED)
        core, _bonus = _skills_of(profile)
        salary_range = _get(profile, "salary_range")
        direction = directions.setdefault(
            key,
            {
                "title": title,
                "title_key": key,
                "levels": [],
                "profile_ids": [],
                "core_skills": [],
                "salary_range": salary_range,
            },
        )
        if level not in direction["levels"]:
            direction["levels"].append(level)
        direction["profile_ids"].append(_get(profile, "id"))
        for skill in core:
            if skill not in direction["core_skills"]:
                direction["core_skills"].append(skill)

        bounds = _salary_range_of(profile)
        if bounds:
            lows.append(bounds[0])
            highs.append(bounds[1])
            medians.append(int(median([bounds[0], bounds[1]])))

        card = _get(profile, "aggregate_card")
        if isinstance(card, dict) and isinstance(card.get("posting_count"), (int, float)):
            posting_count += int(card["posting_count"])
        industry = _get(profile, "industry")
        if industry:
            industries[str(industry)] += 1
        education = _get(profile, "education_requirement")
        if education:
            educations[str(education)] += 1
        child_cards.append(
            {
                "id": _get(profile, "id"),
                "title": title,
                "level": normalise_level(level),
                "salary_range": salary_range,
                "core_skills": core[:12],
                "summary": _get(profile, "summary"),
            }
        )

    envelope = _render_range(min(lows), max(highs)) if lows else None
    median_range = _render_range(int(median(lows)), int(median(highs))) if lows else None
    salary_range = median_range or envelope
    education = educations.most_common(1)[0][0] if educations else None
    industry = industries.most_common(1)[0][0] if industries else None
    direction_list = list(directions.values())

    parts: list[str] = []
    names = [d["title"] for d in direction_list if d["title"]]
    if names:
        shown = "、".join(names[:12])
        parts.append(
            f"{category_title}覆盖 {len(names)} 个细分方向：{shown}{' 等' if len(names) > 12 else ''}。"
        )
    if core_tags:
        parts.append(f"常见技能：{'、'.join(core_tags[:10])}。")
    if envelope:
        parts.append(f"薪资区间：{envelope}（中位区间 {median_range}）。")
    if education:
        parts.append(f"学历要求：{education}。")
    parts.append(f"由 {len(children)} 份细分画像汇总而成")
    if posting_count:
        parts.append(f"（样本 {posting_count} 条）")
    summary = "".join(parts).rstrip("。") + "。"

    aggregate_card = {
        "rollup": True,
        "prompt_version": CATEGORY_ROLLUP_VERSION,
        "category": category_title,
        "directions": direction_list,
        "children": child_cards,
        "core_skills": core_tags,
        "bonus_skills": bonus_tags,
        "salary_range": {"envelope": envelope, "median": median_range},
        "posting_count": posting_count,
        "job_profile_ids": [_get(p, "id") for p in children],
    }
    return {
        "title": category_title,
        "industry": industry,
        "summary": summary,
        "hard_skills": {
            "tags": core_tags,
            "bonus_tags": bonus_tags,
            "source": "category_rollup",
            "directions": len(direction_list),
        },
        "salary_range": salary_range,
        "salary_stats": {
            "envelope": envelope,
            "median": median_range,
            "n": len(children),
            "sources": ["category_rollup"],
        },
        "education_requirement": education,
        "aggregate_card": aggregate_card,
        "source_data_ids": {"children": [_get(p, "id") for p in children]},
    }


async def backfill_profile_family_ids(session: AsyncSession) -> int:
    """存量细分画像还没挂 `family_id` 的，按岗位名/别名归到细分族（只填空，不覆盖已有归属）。"""
    from app.domain.services.job_industry_service import load_family_index

    index = await load_family_index(session)
    profiles = list(
        (
            await session.execute(
                select(JobProfile).where(
                    JobProfile.node_type == "specialty",
                    JobProfile.family_id.is_(None),
                )
            )
        ).scalars()
    )
    changed = 0
    for profile in profiles:
        family = resolve_family(profile.title, index)
        if family and family.get("id") is not None:
            profile.family_id = int(family["id"])
            changed += 1
    if changed:
        await session.flush()
    return changed


async def _one_category(
    session: AsyncSession,
    category: JobFamily,
    *,
    child_family_ids: list[int] | None = None,
    children: list[JobProfile] | None = None,
    existing_by_key: dict[str, JobProfile] | None = None,
) -> tuple[bool, int, str]:
    """重算一个大类的汇总画像。返回 `(rolled, linked_profiles, skip_reason)`。

    可传入 `rollup_categories` 批量预加载的 `child_family_ids / children / existing_by_key`；
    不传时保持单大类查询的旧行为。批量模式下每个大类不再发 3 条 SELECT，
    一次全量重算 33 个大类从 ~100 条 SQL 降到 4 条。
    """
    if child_family_ids is None:
        child_family_ids = list(
            (
                await session.execute(
                    select(JobFamily.id).where(
                        JobFamily.parent_id == category.id,
                        JobFamily.level == 2,
                    )
                )
            ).scalars()
        )
    if not child_family_ids:
        return False, 0, "没有挂细分岗位族"

    if children is None:
        children = list(
            (
                await session.execute(
                    select(JobProfile)
                    .where(
                        JobProfile.node_type == "specialty",
                        JobProfile.family_id.in_(child_family_ids),
                    )
                    .order_by(JobProfile.id)
                )
            ).scalars()
        )
    if not children:
        return False, 0, "细分族还没有画像"

    summary = summarize_category(category.title, children)
    title_key = normalise_title(category.title)

    if existing_by_key is not None:
        existing = existing_by_key.get(title_key)
    else:
        existing = (
            await session.execute(
                select(JobProfile)
                .where(
                    JobProfile.title_key == title_key,
                    JobProfile.level == LEVEL_UNLIMITED,
                    JobProfile.employment_type == "全职",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
    if existing is not None and existing.node_type != "category":
        # 与已有细分画像同名同等级：唯一键冲突，不覆盖用户数据，跳过并留痕
        return False, 0, "与同名细分画像冲突，未覆盖"

    if existing is None:
        profile = JobProfile(
            title=category.title,
            level=LEVEL_UNLIMITED,
            employment_type="全职",
            node_type="category",
        )
        session.add(profile)
    else:
        profile = existing

    profile.family_id = category.id
    profile.parent_id = None
    profile.node_type = "category"
    profile.industry = summary["industry"]
    profile.summary = summary["summary"]
    profile.hard_skills = summary["hard_skills"]
    profile.salary_range = summary["salary_range"]
    profile.salary_stats = summary["salary_stats"]
    profile.education_requirement = summary["education_requirement"]
    profile.aggregate_card = summary["aggregate_card"]
    profile.source_data_ids = summary["source_data_ids"]
    await session.flush()
    if existing_by_key is not None:
        existing_by_key[title_key] = profile

    linked = 0
    for child in children:
        if child.parent_id != profile.id:
            child.parent_id = profile.id
            linked += 1
    await session.flush()
    return True, linked, ""


async def rollup_categories(
    session: AsyncSession,
    *,
    category_family_ids: set[int] | None = None,
    industry_code: str | None = None,
) -> dict[str, Any]:
    """重算大类汇总画像（默认全部大类，可限定某几个/某个行业）。只 flush，不 commit。"""
    backfilled = await backfill_profile_family_ids(session)

    query = select(JobFamily).where(JobFamily.level == 1).order_by(JobFamily.priority, JobFamily.id)
    if category_family_ids is not None:
        if not category_family_ids:
            return {
                "categories": 0,
                "rolled": 0,
                "skipped": 0,
                "linked_profiles": 0,
                "backfilled_family_ids": backfilled,
                "skipped_reasons": [],
            }
        query = query.where(JobFamily.id.in_(category_family_ids))
    if industry_code:
        query = query.where(JobFamily.industry_code == industry_code)
    categories = list((await session.execute(query)).scalars())

    stats: dict[str, Any] = {
        "categories": len(categories),
        "rolled": 0,
        "skipped": 0,
        "linked_profiles": 0,
        "backfilled_family_ids": backfilled,
        "skipped_reasons": [],
    }
    # 批量预加载：每个大类原本各自 3 条 SELECT（子族 id / 子画像 / 已有汇总画像），
    # 改成整批 4 条查询；循环里只保留每大类一次 flush（新画像要拿 id 挂子画像）。
    category_ids = [int(c.id) for c in categories]
    child_family_map: dict[int, list[int]] = {}
    children_by_category: dict[int, list[JobProfile]] = {}
    existing_by_key: dict[str, JobProfile] = {}
    if category_ids:
        for cid, pid in (
            await session.execute(
                select(JobFamily.id, JobFamily.parent_id).where(
                    JobFamily.parent_id.in_(category_ids),
                    JobFamily.level == 2,
                )
            )
        ).all():
            child_family_map.setdefault(int(pid), []).append(int(cid))
        family_to_category = {
            cid: pid for pid, cids in child_family_map.items() for cid in cids
        }
        all_child_ids = sorted(family_to_category)
        if all_child_ids:
            for profile in (
                await session.execute(
                    select(JobProfile)
                    .where(
                        JobProfile.node_type == "specialty",
                        JobProfile.family_id.in_(all_child_ids),
                    )
                    .order_by(JobProfile.id)
                )
            ).scalars():
                parent_category_id = family_to_category.get(int(profile.family_id))
                if parent_category_id is not None:
                    children_by_category.setdefault(parent_category_id, []).append(profile)
        title_keys = {normalise_title(c.title) for c in categories}
        if title_keys:
            for profile in (
                await session.execute(
                    select(JobProfile).where(
                        JobProfile.title_key.in_(title_keys),
                        JobProfile.level == LEVEL_UNLIMITED,
                        JobProfile.employment_type == "全职",
                    )
                )
            ).scalars():
                existing_by_key.setdefault(str(profile.title_key), profile)

    for category in categories:
        rolled, linked, reason = await _one_category(
            session,
            category,
            child_family_ids=child_family_map.get(int(category.id), []),
            children=children_by_category.get(int(category.id), []),
            existing_by_key=existing_by_key,
        )
        if rolled:
            stats["rolled"] += 1
            stats["linked_profiles"] += linked
        else:
            stats["skipped"] += 1
            if len(stats["skipped_reasons"]) < 20:
                stats["skipped_reasons"].append(f"{category.title}：{reason}")
    await session.flush()
    logger.info("Category rollup | {}", json.dumps(stats, ensure_ascii=False))
    return stats
