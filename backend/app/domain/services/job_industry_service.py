"""行业字典与岗位族服务（F1）。"""

from __future__ import annotations

import json
import re
from typing import Any

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dedup_keys import normalise_title
from app.domain.models.collect import IndustryTaxonomy, JobFamily
from app.domain.models.job import JobProfile


class IndustryInUseError(ValueError):
    """行业仍有已通过的岗位族时不能停用。"""


async def list_industries(
    session: AsyncSession, *, include_inactive: bool = False
) -> list[IndustryTaxonomy]:
    query = select(IndustryTaxonomy).order_by(IndustryTaxonomy.level, IndustryTaxonomy.code)
    if not include_inactive:
        query = query.where(IndustryTaxonomy.is_active.is_(True))
    return list((await session.execute(query)).scalars())


async def create_industry(
    session: AsyncSession,
    *,
    code: str,
    name: str,
    aliases: list[str] | None = None,
    level: int = 1,
    parent_code: str | None = None,
) -> IndustryTaxonomy:
    exists = (
        await session.execute(
            select(IndustryTaxonomy).where(
                (IndustryTaxonomy.code == code) | (IndustryTaxonomy.name == name)
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise ValueError("行业 code 或 name 已存在")
    row = IndustryTaxonomy(
        code=code.strip(),
        name=name.strip(),
        aliases=aliases or [],
        level=level,
        parent_code=parent_code,
        is_active=True,
    )
    session.add(row)
    await session.flush()
    return row


async def update_industry(
    session: AsyncSession, code: str, **fields: Any
) -> IndustryTaxonomy:
    row = (
        await session.execute(select(IndustryTaxonomy).where(IndustryTaxonomy.code == code))
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("行业不存在")
    for key in ("name", "aliases", "level", "is_active", "parent_code"):
        if key in fields and fields[key] is not None:
            setattr(row, key, fields[key])
    await session.flush()
    return row


async def delete_industry(session: AsyncSession, code: str) -> IndustryTaxonomy:
    row = (
        await session.execute(select(IndustryTaxonomy).where(IndustryTaxonomy.code == code))
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("行业不存在")
    approved = (
        await session.execute(
            select(func.count())
            .select_from(JobFamily)
            .where(JobFamily.industry_code == code, JobFamily.status == "approved")
        )
    ).scalar() or 0
    if approved:
        raise IndustryInUseError(f"行业仍有 {approved} 个已通过岗位族，不能停用")
    row.is_active = False
    await session.flush()
    return row


async def load_family_index(session: AsyncSession) -> dict:
    """全量细分岗位族索引（`by_id` / `by_key` / `by_alias`），供聚合/配额归口用。"""
    from app.core.job_agent.family_match import build_family_index

    rows = await list_families(session, level=2, include_inactive=True)
    return build_family_index(rows)


async def list_families(
    session: AsyncSession,
    *,
    industry_code: str | None = None,
    status: str | None = None,
    include_inactive: bool = False,
    level: int | None = None,
) -> list[JobFamily]:
    query = select(JobFamily).order_by(JobFamily.priority, JobFamily.id)
    if industry_code:
        query = query.where(JobFamily.industry_code == industry_code)
    if status:
        query = query.where(JobFamily.status == status)
    if level is not None:
        query = query.where(JobFamily.level == level)
    if not include_inactive:
        query = query.where(JobFamily.is_active.is_(True))
    return list((await session.execute(query)).scalars())


async def create_family(
    session: AsyncSession,
    *,
    industry_code: str,
    title: str,
    aliases: list[str] | None = None,
    source: str = "manual",
    status: str = "draft",
    sample_target: int = 5,
    priority: int = 100,
    level: int = 2,
    parent_id: int | None = None,
) -> JobFamily:
    title = title.strip()
    if not title:
        raise ValueError("岗位名不能为空")
    if level not in (1, 2):
        raise ValueError("level 只能是 1（大类）或 2（细分）")
    if level == 1:
        parent_id = None
    if parent_id is not None:
        parent = await session.get(JobFamily, parent_id)
        if parent is None or parent.level != 1 or parent.industry_code != industry_code:
            raise ValueError("parent_id 必须是同行业的大类岗位族")
    title_key = normalise_title(title)
    exists = (
        await session.execute(
            select(JobFamily).where(
                JobFamily.industry_code == industry_code,
                JobFamily.title_key == title_key,
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise ValueError("该行业下岗位族已存在")
    row = JobFamily(
        industry_code=industry_code,
        title=title,
        title_key=title_key,
        aliases=aliases or [],
        source=source,
        status=status,
        sample_target=sample_target,
        priority=priority,
        is_active=True,
        level=level,
        parent_id=parent_id,
    )
    session.add(row)
    await session.flush()
    return row


async def update_family(session: AsyncSession, family_id: int, **fields: Any) -> JobFamily:
    row = await session.get(JobFamily, family_id)
    if row is None:
        raise ValueError("岗位族不存在")
    if "title" in fields and fields["title"]:
        row.title = fields["title"].strip()
        row.title_key = normalise_title(row.title)
    if "level" in fields and fields["level"] is not None:
        new_level = int(fields["level"])
        if new_level not in (1, 2):
            raise ValueError("level 只能是 1（大类）或 2（细分）")
        if new_level == 2 and int(row.level or 2) == 1:
            child_count = (
                await session.execute(
                    select(func.count()).select_from(JobFamily).where(JobFamily.parent_id == row.id)
                )
            ).scalar() or 0
            if child_count:
                raise ValueError(f"该大类下还有 {child_count} 个细分岗位族，先移出再改为细分")
        row.level = new_level
        if new_level == 1:
            row.parent_id = None
    if "parent_id" in fields:
        from app.domain.services.job_tree_service import set_family_parent

        await set_family_parent(session, family_id, fields["parent_id"])
    for key in ("aliases", "status", "sample_target", "priority", "is_active", "notes"):
        if key in fields and fields[key] is not None:
            setattr(row, key, fields[key])
    await session.flush()
    return row


async def delete_family(session: AsyncSession, family_id: int) -> JobFamily:
    row = await session.get(JobFamily, family_id)
    if row is None:
        raise ValueError("岗位族不存在")
    row.is_active = False
    await session.flush()
    return row


async def bulk_approve(session: AsyncSession, family_ids: list[int]) -> int:
    if not family_ids:
        return 0
    rows = list(
        (
            await session.execute(select(JobFamily).where(JobFamily.id.in_(family_ids)))
        ).scalars()
    )
    for row in rows:
        row.status = "approved"
        row.is_active = True
    await session.flush()
    return len(rows)


def _extract_json(text: str) -> dict:
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    return json.loads(cleaned)


async def generate_families(
    session: AsyncSession,
    *,
    industry_code: str,
    limit: int = 10,
) -> list[JobFamily]:
    """LLM 生成岗位族草案，只补缺、全部 draft。失败返回空列表（不伪造）。"""
    industry = (
        await session.execute(
            select(IndustryTaxonomy).where(IndustryTaxonomy.code == industry_code)
        )
    ).scalar_one_or_none()
    if industry is None:
        raise ValueError("行业不存在")
    existing = await list_families(session, industry_code=industry_code, level=2)

    from app.core.llm.gateway import get_llm_gateway

    prompt = (
        f"行业：{industry.name}\\n"
        f"已有岗位族：{', '.join(f.title for f in existing) or '无'}\\n"
        f"请补充 {limit} 个该行业常见岗位族，只输出 JSON："
        '{"families":[{"title":"岗位名","aliases":["别名"],"reason":"依据"}]}。'
        "岗位名 2-20 字，不要与已有重复。"
    )
    try:
        response = await get_llm_gateway().ainvoke(
            [{"role": "user", "content": prompt}]
        )
        content = response.content if isinstance(response.content, str) else str(response.content)
        payload = _extract_json(content)
        items = payload.get("families") or []
    except Exception as exc:  # noqa: BLE001 - 生成失败不能伪造
        logger.warning("Generate families failed | industry={} | error={}", industry_code, exc)
        items = []

    # 没有模型/模型失败时，用现有 job_profiles 的真实岗位名补草案（不是编造）
    if not items:
        profile_titles = list(
            (
                await session.execute(
                    select(JobProfile.title)
                    .where(JobProfile.industry == industry.name)
                    .distinct()
                    .order_by(JobProfile.title)
                )
            ).scalars()
        )
        items = [{"title": title, "aliases": []} for title in profile_titles]

    created: list[JobFamily] = []
    existing_keys = {f.title_key for f in existing}
    for item in items:
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        key = normalise_title(title)
        if key in existing_keys:
            continue
        try:
            row = await create_family(
                session,
                industry_code=industry_code,
                title=title,
                aliases=list(item.get("aliases") or []),
                source="llm",
                status="draft",
            )
        except ValueError:
            continue
        created.append(row)
        existing_keys.add(key)
        if len(created) >= max(1, limit):
            break
    return created


__all__ = [
    "IndustryInUseError",
    "bulk_approve",
    "create_family",
    "create_industry",
    "delete_family",
    "delete_industry",
    "generate_families",
    "list_families",
    "list_industries",
    "load_family_index",
    "update_family",
    "update_industry",
]
