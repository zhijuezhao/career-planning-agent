"""实习僧适配器（F2）：列表 SSR + 详情 NUXT 解析。"""

from __future__ import annotations

import asyncio
import html
import json
import re
from datetime import date, datetime, timezone
from urllib.parse import quote

import httpx
from loguru import logger

from app.config import get_settings
from app.core.job_agent.collect.adapters.registry import register_source
from app.core.job_agent.collect.keywords import search_keywords
from app.core.job_agent.collect.salary import parse_salary
from app.core.job_agent.collect.types import CollectTarget, RawJobRow, SourceBlocked, SourceUnavailable

_LIST_URL = "https://www.shixiseng.com/interns"
_DETAIL_URL = "https://www.shixiseng.com/intern/{uuid}"
_UUID_RE = re.compile(r'uuid:"(inn_[a-z0-9]+)"')
_ASSIGN_RE = re.compile(
    r'g\.(?P<key>[A-Za-z_][\w]*)\s*=\s*(?P<value>"(?:\\.|[^"\\])*"|true|false|null|-?\d+(?:\.\d+)?)'
)
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def _clean(value: str | None) -> str | None:
    if not value:
        return None
    text = html.unescape(str(value))
    text = re.sub(r"<[^>]+>", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text or None


def _nuxt_fields(text: str) -> dict[str, object]:
    fields: dict[str, object] = {}
    for match in _ASSIGN_RE.finditer(text):
        raw = match.group("value")
        try:
            fields[match.group("key")] = json.loads(raw)
        except json.JSONDecodeError:
            fields[match.group("key")] = raw.strip('"')
    return fields


def _city_from(address: str | None) -> str | None:
    if not address:
        return None
    parts = re.split(r"[/\s]+", str(address))
    for part in parts:
        if part.endswith("市"):
            return part[:-1]
    # 地址不含“市”时不要拿街道/园区当城市；交给 target.city 兜底
    return None


def _parse_detail(uuid: str, text: str, target: CollectTarget) -> RawJobRow | None:
    fields = _nuxt_fields(text)
    title = _clean(str(fields.get("iname") or ""))
    if not title:
        return None
    salary = _clean(str(fields.get("salary_desc") or ""))
    low, high = parse_salary(salary)
    end_raw = fields.get("endtime")
    expire_at = None
    if isinstance(end_raw, str):
        try:
            expire_at = datetime.combine(date.fromisoformat(end_raw), datetime.min.time(), tzinfo=timezone.utc)
        except ValueError:
            expire_at = None
    description = _clean(str(fields.get("info") or ""))
    requirements = _clean(str(fields.get("job_requirements") or ""))
    return RawJobRow(
        title=title[:200],
        source_url=_DETAIL_URL.format(uuid=uuid),
        source_domain="www.shixiseng.com",
        company=_clean(str(fields.get("cname") or "")),
        city=_city_from(str(fields.get("address") or fields.get("company_city") or "")) or target.city,
        salary=salary,
        salary_min_monthly=low,
        salary_max_monthly=high,
        industry=_clean(str(fields.get("industry") or "")),
        industry_code=target.industry_code,
        description=description,
        requirements=requirements,
        expire_at=expire_at,
        employment_type="实习",
        raw_payload={
            "uuid": uuid,
            "scale": fields.get("scale"),
            "degree": fields.get("degree"),
            "skills": fields.get("skill"),
            "address": fields.get("address"),
            "adapter": "shixiseng",
        },
    )


@register_source("shixiseng")
class ShixisengAdapter:
    name = "shixiseng"

    async def _get(self, client: httpx.AsyncClient, url: str, **kwargs) -> str:
        settings = get_settings()
        try:
            resp = await client.get(url, headers=_HEADERS, timeout=settings.collect_request_timeout_s, **kwargs)
        except httpx.HTTPError as exc:
            raise SourceUnavailable(f"实习僧请求失败: {exc}") from exc
        if resp.status_code >= 400:
            raise SourceBlocked(f"实习僧 HTTP {resp.status_code}")
        text = resp.text
        if len(text) < 5000 or "Security Verification" in text or "安全验证" in text:
            raise SourceBlocked("实习僧返回验证/空壳页")
        return text

    async def fetch(self, target: CollectTarget) -> list[RawJobRow]:
        rows: list[RawJobRow] = []
        seen: set[str] = set()
        limit = max(1, target.max_items)
        max_pages = max(1, target.max_pages)
        pages_used = 0
        keywords = search_keywords(target)
        async with httpx.AsyncClient(follow_redirects=True) as client:
            for keyword in keywords:
                for page in range(1, max_pages + 1):
                    if pages_used >= max_pages or len(rows) >= limit:
                        break
                    pages_used += 1
                    url = (
                        f"{_LIST_URL}?keyword={quote(keyword)}"
                        f"&city={quote(target.city or '全国')}&type=intern&page={page}"
                    )
                    text = await self._get(client, url)
                    uuids = [u for u in _UUID_RE.findall(text) if u not in seen]
                    if not uuids:
                        break
                    for uuid in uuids:
                        seen.add(uuid)
                        if len(rows) >= limit:
                            break
                        try:
                            detail = await self._get(client, _DETAIL_URL.format(uuid=uuid))
                            row = _parse_detail(uuid, detail, target)
                            if row:
                                row.raw_payload["keyword"] = keyword
                                rows.append(row)
                        except SourceBlocked:
                            raise
                        except (SourceUnavailable, ValueError) as exc:
                            logger.warning("实习僧详情失败 | uuid={} | error={}", uuid, exc)
                        await asyncio.sleep(0.2)
                    if len(rows) >= limit or len(uuids) < 20:
                        break
        return rows[:limit]


__all__ = ["ShixisengAdapter"]
