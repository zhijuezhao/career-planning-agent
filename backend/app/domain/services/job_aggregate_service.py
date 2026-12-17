"""岗位聚合编排（B4-c 的「阶段 8」）：把原始行综合成**分等级的岗位画像**。

用户 2026-10-03 拍板的顺序 **S2 + B**：

1. 规则**初判**每条招聘的等级（带依据）→ 按 `(岗位名, 等级)` 分组 → 规则**终裁**
   （不足 `MIN_GROUP_SIZE` 并入「不限」）；
2. 组内 LLM **综合**出一份「岗位综合画像卡」（取其精华去其糟粕，并显式说出丢了什么）；
3. 对**这张卡**评一次六维（而不是逐条评分再平均）。

**为什么聚合读 `job_raw_data` 而不是"边导入边算"**：

* 切片是逐片提交的，一个岗位组会跨片；只有**全部片落完之后**才看得到完整的一组；
* 逐行 upsert 是"后一条覆盖前一条"，本质上无法聚合（旧实现就是这样把 60 条招聘塌成
  最后一条的画像的）；
* 从 `job_raw_data` 重跑聚合**不用重烧抽取的 LLM 额度**。

所以本模块是**幂等**的：随时可以整表重跑，结果只由 `job_raw_data` 决定
（`scripts/rerun_aggregate.py` 走的就是这条路）。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.job_agent.aggregate import (
    _row_field,
    build_group_input,
    compute_salary_stats,
    display_title,
    group_raw_rows,
)
from app.core.job_agent.family_match import group_family_id
from app.core.job_agent.levels import LEVEL_UNLIMITED
from app.core.job_agent.tools.job_aggregator import job_aggregator
from app.core.job_agent.tools.portrait_builder import portrait_builder
from app.core.job_agent.tools.pre_cleaner import _clean_industry
from app.core.skills import (
    BONUS_SKILL_LIMIT,
    CORE_SKILL_LIMIT,
    normalise_skills,
)
from app.domain.models.collect import IndustryTaxonomy, JobProfileIndustry
from app.domain.models.job import JobRawData
from app.domain.services.company_service import link_job_company, upsert_company
from app.domain.services.job_industry_service import load_family_index
from app.domain.services.job_persist_service import upsert_job_profile

__all__ = ["AGGREGATE_PROMPT_VERSION", "aggregate_roles", "raw_row_to_dict"]

#: 综合卡提示词版本 —— 落进卡片，便于"只重跑聚合"时对比两版结果的差异
AGGREGATE_PROMPT_VERSION = "job_aggregate/v1"

#: 单个岗位组最多综合多少条（护栏；正常最大组 29 条，远低于此值）
MAX_POSTINGS_PER_GROUP = 120


def raw_row_to_dict(row: JobRawData) -> dict[str, Any]:
    """把 ORM 行转成聚合层能读的 dict（列 + payload 一起带上）。"""
    return {
        "title": row.title,
        "company": row.company,
        "city": row.city,
        "salary": row.salary,
        "industry": row.industry,
        "description": row.description,
        "requirements": row.requirements,
        "payload": row.payload or {},
        "source": getattr(row, "source", None),
        "collector": getattr(row, "collector", None),
        "family_id": getattr(row, "family_id", None),
    }


async def _load_raw_rows(session: AsyncSession) -> list[dict]:
    """读全部原始行（只取 `is_active` 的：被停用的行不该参与综合）。"""
    result = await session.execute(
        select(JobRawData).where(JobRawData.is_active.is_(True)).order_by(JobRawData.id)
    )
    return [raw_row_to_dict(row) for row in result.scalars().all()]


def _industry_value(row: Any) -> str | None:
    value = row.get("industry") if isinstance(row, dict) else getattr(row, "industry", None)
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return _clean_industry(text) or text


def _industry_stats(rows: list[Any]) -> tuple[Counter[str], str | None]:
    """P0-1：按组内原始行的 industry 归一化计数，返回 (分布, 主导行业)。"""
    counter: Counter[str] = Counter()
    for row in rows:
        value = _industry_value(row)
        if value:
            counter[value] += 1
    dominant = counter.most_common(1)[0][0] if counter else None
    return counter, dominant


async def aggregate_roles(
    session: AsyncSession,
    *,
    titles: set[str] | None = None,
    dry_run: bool = False,
    min_postings: int = 0,
) -> dict:
    """把所有（或指定 `title_key` 的）岗位组综合成画像并落库。

    Args:
        session: 数据库会话。
        titles: 只处理这些 `title_key`（用于"只重算本次导入碰到的岗位"）；None = 全部。
        dry_run: True 时只跑 LLM、**不落库**（用于预览综合质量）。

    Returns:
        统计 dict（可直接写进 `data_import_jobs.stats.aggregate`）::

            {
              "groups": 87, "ok": 85, "failed": 2,
              "postings": 487, "elapsed_s": 210.5,
              "by_level": {"初级": 40, ...},
              "errors": ["java/初级：TimeoutError..."],
              "dry_run": false
            }
    """
    started = time.monotonic()
    rows = await _load_raw_rows(session)
    # 岗位二级树第二步：命中细分岗位族的行按岗位族归口分组（Web前端 / 别名写法 凑同一组），
    # 没命中的行仍按原岗位名分组；`min_postings` 负责小组合并（≥ 门槛即聚合）。
    family_index = await load_family_index(session)
    groups = group_raw_rows(
        rows, titles=titles, min_postings=min_postings, family_index=family_index
    )

    stats: dict[str, Any] = {
        "groups": len(groups),
        "ok": 0,
        "failed": 0,
        "skipped_empty": 0,
        "postings": 0,
        "by_level": {},
        "errors": [],
        # 岗位向量写入成功数（`ok - embedded` 就是向量失败数；画像仍然落库）
        "embedded": 0,
        "dry_run": dry_run,
        "prompt_version": AGGREGATE_PROMPT_VERSION,
        "rolled_categories": {},
    }
    affected_family_ids: set[int] = set()

# ── 阶段 A：先算出"每组要问 LLM 什么"（纯计算，不碰 DB）─────────────────
    eligible: list[dict[str, Any]] = []
    for (title_key, level), group_rows in sorted(groups.items()):
        if not group_rows:
            stats["skipped_empty"] += 1
            continue
        # 门槛：够 `min_postings` 就聚合，取该组**当前全部**岗位，不按"正好 5 条"切批；
        # 不够的组跳过、留在 raw 等配额补采（见 `profile_quota_service`）。
        if min_postings and len(group_rows) < min_postings:
            stats["skipped_below_min"] = stats.get("skipped_below_min", 0) + 1
            continue
        if len(group_rows) > MAX_POSTINGS_PER_GROUP:
            group_rows = group_rows[:MAX_POSTINGS_PER_GROUP]

        eligible.append(
            {
                "title_key": title_key,
                "level": level,
                "family_id": group_family_id(group_rows),
                "group_rows": group_rows,
                # 归口到细分族时，`display_title` 返回岗位族名；否则仍是原始岗位名众数
                "role": display_title(group_rows) or title_key,
                "group_input": build_group_input(group_rows),
                "salary_stats": compute_salary_stats(group_rows),
                "industries": _industry_stats(group_rows),
            }
        )

    # ── 阶段 B：并发跑 LLM（综合卡 + 六维画像），仍然不碰 DB ────────────────
    # 以前是"一组接一组"：19 组 = 38 次串行调用，真机审批一次要 290~350 秒。
    # 这里只把**纯计算**并发化；落库留在阶段 C 按原顺序串行执行，
    # 因为 AsyncSession 不是并发安全的（同一 session 并发写会互相踩事务）。
    concurrency = max(1, int(getattr(get_settings(), "aggregate_concurrency", 3) or 3))
    call_timeout = float(getattr(get_settings(), "aggregate_llm_timeout_s", 120) or 120)
    semaphore = asyncio.Semaphore(concurrency)

    async def _prepare(item: dict[str, Any]) -> None:
        async with semaphore:
            try:
                card = await asyncio.wait_for(
                    job_aggregator.ainvoke(
                        {
                            "group_input": item["group_input"],
                            "role": item["role"],
                            "level": item["level"],
                            "posting_count": len(item["group_rows"]),
                        }
                    ),
                    timeout=call_timeout,
                )
            except Exception as exc:  # noqa: BLE001 - 单组超时/报错只算这一组失败
                item["error"] = f"{type(exc).__name__}: {exc}"[:200]
                return
            item["card"] = card if isinstance(card, dict) else {}
            if not item["card"].get("aggregate_ok"):
                return

            industry_distribution, dominant_industry = item["industries"]
            card_payload = {
                key: value
                for key, value in item["card"].items()
                if key not in ("aggregate_ok", "aggregate_error", "aggregate_problems")
            }
            # 把薪资统计并进卡片交给画像，让六维评分看得到真实薪资区间（而不是某一条的）
            card_payload["salary_range"] = {
                "envelope": item["salary_stats"]["envelope"],
                "median": item["salary_stats"]["median"],
            }
            # P0-1：行业不再依赖模型产出 `top_industries`（提示词历史上从未产出该键）；
            # 直接从本组原始行的 industry 归一化计数，主导行业 + 分布一起落库。
            card_payload["top_industries"] = [name for name, _count in industry_distribution.most_common()]
            card_payload["industry_distribution"] = dict(industry_distribution)
            item["card_payload"] = card_payload
            item["industry"] = dominant_industry

            try:
                item["portrait"] = await asyncio.wait_for(
                    portrait_builder.ainvoke(
                        {"job_data": json.dumps(card_payload, ensure_ascii=False)}
                    ),
                    timeout=call_timeout,
                )
            except Exception as exc:  # noqa: BLE001 - 画像失败按"默认值 + 可见失败"处理
                item["portrait"] = {"portrait_ok": False, "portrait_error": str(exc)[:200]}

    if eligible:
        await asyncio.gather(*(_prepare(item) for item in eligible))

    # ── 阶段 C：按原顺序落库（唯一碰 DB 的地方）──────────────────────────────
    for item in eligible:
        title_key = item["title_key"]
        level = item["level"]
        group_rows = item["group_rows"]
        role = item["role"]
        salary_stats = item["salary_stats"]
        stats["postings"] += len(group_rows)
        stats["by_level"][level] = stats["by_level"].get(level, 0) + 1

        if item.get("error"):
            stats["failed"] += 1
            if len(stats["errors"]) < 10:
                stats["errors"].append(f"{title_key}/{level}：{item['error']}")
            logger.warning(
                "综合卡调用失败，跳过该组 | title={!r} | level={} | error={}",
                title_key,
                level,
                item["error"],
            )
            continue

        card = item.get("card") or {}
        if not card.get("aggregate_ok"):
            stats["failed"] += 1
            if len(stats["errors"]) < 10:
                stats["errors"].append(f"{title_key}/{level}：{card.get('aggregate_error')}")
            logger.warning(
                "综合卡失败，跳过该组 | title={!r} | level={} | error={}",
                title_key,
                level,
                card.get("aggregate_error"),
            )
            continue

        card_payload = dict(item["card_payload"])
        industry_distribution = card_payload["industry_distribution"]
        dominant_industry = item.get("industry")
        card["top_industries"] = list(card_payload["top_industries"])
        card["industry"] = dominant_industry
        portrait = item.get("portrait") or {}

        embedded = False
        if not dry_run:
            family_id = item.get("family_id")
            embedded = await _upsert_group(
                session,
                title=role,
                level=level,
                family_id=family_id,
                salary_stats=salary_stats,
                card=card,
                card_payload=card_payload,
                portrait=portrait,
                posting_count=len(group_rows),
                group_rows=group_rows,
                industry=dominant_industry,
                industry_distribution=dict(industry_distribution),
            )
            if embedded:
                stats["embedded"] += 1
            if family_id is not None:
                affected_family_ids.add(int(family_id))

        stats["ok"] += 1
        if not portrait.get("portrait_ok", True):
            stats.setdefault("portrait_failed", 0)
            stats["portrait_failed"] += 1

    # ── 阶段 D：大类汇总画像 ───────────────────────────────────────────────────
    # 细分画像有新产出/更新后，把它所属「大类」的汇总画像重算一遍（确定性汇总，不调 LLM）。
    # 只重算本次碰到的大类，不动别的；失败不影响已经落好的细分画像。
    if not dry_run and affected_family_ids:
        category_ids = {
            int(family_index["by_id"][fid]["parent_id"])
            for fid in affected_family_ids
            if fid in family_index["by_id"] and family_index["by_id"][fid].get("parent_id")
        }
        if category_ids:
            try:
                from app.domain.services.job_category_service import rollup_categories

                stats["rolled_categories"] = await rollup_categories(
                    session, category_family_ids=category_ids
                )
            except Exception as exc:  # noqa: BLE001 - 大类汇总失败不拖垮细分聚合
                logger.warning("Category rollup failed | categories={} | error={}", category_ids, exc)
                stats["rolled_categories"] = {"error": str(exc)[:200]}

    if not dry_run:
        await session.commit()

    stats["elapsed_s"] = round(time.monotonic() - started, 1)
    logger.info(
        "岗位聚合完成 | groups={} ok={} failed={} postings={} elapsed={}s dry_run={}",
        stats["groups"],
        stats["ok"],
        stats["failed"],
        stats["postings"],
        stats["elapsed_s"],
        dry_run,
    )
    return stats


async def _upsert_group(
    session: AsyncSession,
    *,
    title: str,
    level: str,
    family_id: int | None = None,
    salary_stats: dict,
    card: dict,
    card_payload: dict,
    portrait: dict,
    posting_count: int,
    group_rows: list[dict] | None = None,
    industry: str | None = None,
    industry_distribution: dict[str, int] | None = None,
) -> bool:
    """把一组的综合结果写成一条 `job_profiles`（按 `(title_key, level)` 幂等），并写岗位向量。

    返回**是否成功写入向量**（`False` = 向量失败/降级，画像本身仍已落库）。

    B5（2026-10-03）：技能在落库前再走一遍**归一化 + 数量上限**。
    提示词里已经要求模型输出"最基础的技术名词、核心≤20 / 加分≤10"，
    但提示词是**约定**不是**保证** —— 这里做第二道防线（生成时预防 + 落库前归一双保险）。
    """
    from app.core.matching.job_matcher import embed_job
    # 归一化 + 去重 + 上限（用户 2026-10-03：核心 ≤20 / 加分 ≤10）
    core_skills = normalise_skills(card.get("core_skills"), limit=CORE_SKILL_LIMIT)
    bonus_skills = normalise_skills(card.get("bonus_skills"), limit=BONUS_SKILL_LIMIT)
    # 加分技能里若已经出现在核心技能里，就不重复（归一化后可能撞上）
    core_keys = {skill.lower() for skill in core_skills}
    bonus_skills = [skill for skill in bonus_skills if skill.lower() not in core_keys]

    data: dict[str, Any] = {
        "title": title,
        "level": level if level else LEVEL_UNLIMITED,
        # 岗位二级树：细分画像挂在所属细分族下面（没命中岗位族时为 None，仍按岗位名成画像）
        "family_id": family_id,
        "node_type": "specialty",
        # 薪资主值按用户 2026-12-08 硬规则取**中位数**，包络/原文留在 salary_stats
        "salary": salary_stats.get("median") or salary_stats.get("envelope"),
        "salary_stats": salary_stats,
        # 岗位信息：来源表格/确定性解析，模型派生流程不许覆盖（field_groups 的约定）
        # P0-1：行业来自组内原始行计数，不读模型卡里的 top_industries
        "industry": industry,
        "hard_skills": {
            "tags": core_skills,
            "bonus_tags": bonus_skills,
            "source": "aggregate_card",
            "postings": posting_count,
        },
        "education_requirement": card.get("education_range"),
        "experience_requirement": card.get("experience_range"),
        # 画像：六维 + 前景 + 摘要（`portrait_payload` 会按白名单取）
        "six_dimensions": portrait.get("six_dimensions"),
        "outlook": portrait.get("outlook"),
        "summary": portrait.get("summary"),
        # 可审计的综合卡（含 excluded_noise / level_objections / 提示词版本）。
        # ⚠️ 审计三件套**显式兜底**：不能依赖调用方传进来的 `card_payload` 里恰好有它们 ——
        # "丢了什么、为什么丢、等级判得对不对"正是这张卡存在的理由。
        "aggregate_card": {
            **card_payload,
            "excluded_noise": list(card.get("excluded_noise") or []),
            "level_objections": list(card.get("level_objections") or []),
            "aggregate_problems": list(card.get("aggregate_problems") or []),
            "prompt_version": AGGREGATE_PROMPT_VERSION,
            "posting_count": posting_count,
            "industry_distribution": industry_distribution or {},
            "portrait_ok": portrait.get("portrait_ok"),
            "portrait_error": portrait.get("portrait_error"),
        },
    }
    profile, _created = await upsert_job_profile(session, data)

    # 保留「谁在招谁」：聚合组内的公司全部回写 job_company_links（幂等累加）。
    seen_companies: set[str] = set()
    for row in group_rows or []:
        company_name = _row_field(row, "company")
        if not company_name or str(company_name) in seen_companies:
            continue
        seen_companies.add(str(company_name))
        company = await upsert_company(
            session,
            str(company_name),
            industry=industry,
            city=_row_field(row, "city"),
        )
        if company is not None:
            await link_job_company(
                session,
                job_profile_id=profile.id,
                company_id=company.id,
                source=str(_row_field(row, "source") or _row_field(row, "collector") or "collect")[:20],
                city=_row_field(row, "city"),
                salary=_row_field(row, "salary"),
                source_url=_row_field(row, "source_url"),
            )

    # 行业多标签：保留聚合组的行业分布，不只写 profile.industry 单值。
    for name, count in (industry_distribution or {}).items():
        taxonomy = (
            await session.execute(
                select(IndustryTaxonomy).where(IndustryTaxonomy.name == name).limit(1)
            )
        ).scalar_one_or_none()
        if taxonomy is None:
            continue
        link = (
            await session.execute(
                select(JobProfileIndustry).where(
                    JobProfileIndustry.job_profile_id == profile.id,
                    JobProfileIndustry.industry_code == taxonomy.code,
                )
            )
        ).scalar_one_or_none()
        share = round(float(count) / max(1, posting_count), 4)
        if link is None:
            session.add(
                JobProfileIndustry(
                    job_profile_id=profile.id,
                    industry_code=taxonomy.code,
                    posting_count=int(count),
                    share=share,
                )
            )
        else:
            link.posting_count = int(count)
            link.share = share
    # 岗位向量：匹配阶段（`search_jobs_by_vector`）**只读** `job_match_embeddings`，
    # 而导入链路（persist / 聚合）原本**从不写它** —— 原来只有管理员手动新建或
    # `POST /admin/jobs/{id}/re-embed` 才会写。结果：导入 87 条画像、向量表 0 行，
    # 学生端匹配必然提示"岗位库还没有可用的岗位向量"（2026-10-04 实测）。
    # `embed_job` 自己吞异常只打 warning，所以向量失败不会拖垮聚合（画像照样落库）。
    embedded = await embed_job(profile.id, session=session)
    return embedded is not None
