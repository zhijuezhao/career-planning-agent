"""AI 自主行业发现（S6）：模型定行业 + 岗位族，再交给采集。

为什么单独一个服务：
    `generate_families` 只补一个**已知**行业的岗位族；自主采集要连行业一起定，
    所以这里做"行业 → 岗位族"一次性生成，并把结果写进行业字典/岗位族（已批准，
    这样 `job_collect` 的 family_ids 分支才认）。

不伪造原则：
    模型不可用 / 输出解析不出来时，**不编造岗位族**，回落行业字典里已有的已批准岗位族，
    并在返回里标明 `source="existing"`，工作流把它写进任务汇报，管理员一眼能看到
    这一轮用的是模型还是旧数据。
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.models.collect import IndustryTaxonomy, JobFamily
from app.domain.services import job_industry_service


def _extract_json(text: str) -> dict:
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    return json.loads(match.group(0) if match else cleaned)


def _slug(code: str, name: str) -> str:
    """行业 code：模型给的 ASCII 直接用，中文名兜底成 ind_<hash>，不覆盖已有 code。"""
    text = (code or "").strip().lower()
    if text and re.fullmatch(r"[a-z0-9_\-]{2,40}", text):
        return text
    return f"ind_{uuid.uuid5(uuid.NAMESPACE_DNS, name).hex[:8]}"


def _industry_prompt(hint: str, industry_limit: int, family_limit: int) -> str:
    direction = (hint or "").strip() or "当下招聘量大的主流行业（全行业，不限互联网/IT）"
    return (
        "你是招聘行业的岗位分析助手。"
        f"目标方向：{direction}。\n"
        f"请给出 {industry_limit} 个具体行业，每个行业给出 {family_limit} 个该行业的主流招聘岗位族。\n"
        "只输出 JSON，形如："
        '{"industries":[{"code":"new_energy","name":"新能源","aliases":["新能源"],'
        '"families":[{"title":"电池工艺工程师","aliases":["电池工艺"]}]}]}。\n'
        "约束：不限行业，覆盖真实招聘需求即可（制造业/医疗/金融/教育/零售/物流/建筑等都可以，不要默认只给互联网）；"
        "code 用 2-40 位小写英文/数字/下划线；行业名与岗位名用中文；"
        "岗位名 2-20 字，必须是能招人的真实岗位，不要出现'其他''综合'这类空泛词。"
    )


async def _ensure_industry(
    session: AsyncSession, *, code: str, name: str, aliases: list[str]
) -> IndustryTaxonomy | None:
    exists = (
        await session.execute(
            select(IndustryTaxonomy).where(
                (IndustryTaxonomy.code == code) | (IndustryTaxonomy.name == name)
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        return exists
    try:
        return await job_industry_service.create_industry(
            session, code=code, name=name, aliases=aliases
        )
    except ValueError:
        return None


async def _create_families(
    session: AsyncSession, industry_code: str, items: list[dict], limit: int
) -> list[JobFamily]:
    created: list[JobFamily] = []
    for item in items:
        title = str(item.get("title") or "").strip()
        if not title or len(title) < 2:
            continue
        try:
            row = await job_industry_service.create_family(
                session,
                industry_code=industry_code,
                title=title,
                aliases=[str(a) for a in (item.get("aliases") or []) if str(a).strip()],
                source="llm",
                status="approved",
            )
        except ValueError:
            continue
        created.append(row)
        if len(created) >= max(1, limit):
            break
    return created


async def _fallback_families(session: AsyncSession, limit: int) -> list[JobFamily]:
    return list(
        (
            await session.execute(
                select(JobFamily)
                .where(
                    JobFamily.status == "approved",
                    JobFamily.is_active.is_(True),
                    JobFamily.level == 2,  # 只回落细分族，大类不能当采集目标
                )
                .order_by(JobFamily.priority, JobFamily.id)
                .limit(max(1, limit))
            )
        ).scalars()
    )


async def discover_targets(
    session: AsyncSession,
    *,
    hint: str = "",
    industry_limit: int = 2,
    family_limit: int = 4,
    fallback_limit: int = 4,
) -> dict[str, Any]:
    """返回 `{source, industries, families, note}`；families 一定是真实存在的 ORM 行。"""
    industry_limit = max(1, min(int(industry_limit or 2), 5))
    family_limit = max(1, min(int(family_limit or 4), 8))

    payload: dict[str, Any] = {}
    note = ""
    try:
        from app.core.llm.gateway import get_llm_gateway

        response = await get_llm_gateway().ainvoke(
            [{"role": "user", "content": _industry_prompt(hint, industry_limit, family_limit)}]
        )
        content = response.content if isinstance(response.content, str) else str(response.content)
        payload = _extract_json(content)
    except Exception as exc:  # noqa: BLE001 - 模型不可用要显式回落，不伪造
        logger.warning("Industry discovery LLM failed | hint={} | error={}", hint, exc)
        note = f"模型不可用（{type(exc).__name__}），改用行业字典里已批准的岗位族"
        payload = {}

    industries_out: list[dict[str, str]] = []
    families_out: list[JobFamily] = []
    for item in payload.get("industries") or []:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        code = _slug(str(item.get("code") or ""), name)
        aliases = [str(a) for a in (item.get("aliases") or []) if str(a).strip()]
        industry = await _ensure_industry(session, code=code, name=name, aliases=aliases)
        if industry is None:
            continue
        industries_out.append({"code": industry.code, "name": industry.name})
        families_out.extend(
            await _create_families(
                session, industry.code, list(item.get("families") or []), family_limit
            )
        )
        if len(industries_out) >= industry_limit:
            break

    source = "llm"
    if not families_out:
        source = "existing"
        families_out = await _fallback_families(session, fallback_limit)
        if not note:
            note = "模型没有给出可用的新岗位族，改用行业字典里已批准的岗位族"

    return {
        "source": source,
        "industries": industries_out,
        "families": families_out,
        "note": note,
        "hint": hint,
    }


__all__ = ["discover_targets"]
