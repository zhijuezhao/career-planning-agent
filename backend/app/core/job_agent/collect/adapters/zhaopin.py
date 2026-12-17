"""智联招聘适配器（F2）：只读公开搜索 API + 登录态 Cookie，不绕验证。"""

from __future__ import annotations

import re
from urllib.parse import quote

import httpx
from loguru import logger

from app.config import get_settings
from app.core.job_agent.collect.adapters.registry import register_source
from app.core.job_agent.collect.keywords import search_keywords
from app.core.job_agent.collect.salary import parse_salary
from app.core.job_agent.collect.types import CollectTarget, RawJobRow, SourceBlocked, SourceUnavailable

_SEARCH = "https://fe-api.zhaopin.com/c/i/search/positions"


def _clean(value: object) -> str | None:
    text = re.sub(r"<[^>]+>", "\n", str(value or ""))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text or None


def _first(item: dict, *keys: str) -> object:
    for key in keys:
        if item.get(key) not in (None, "", []):
            return item.get(key)
    return None


@register_source("zhaopin")
class ZhaopinAdapter:
    name = "zhaopin"

    async def fetch(self, target: CollectTarget) -> list[RawJobRow]:
        settings = get_settings()
        cookie = (settings.zhaopin_cookie or "").strip()
        if not cookie:
            raise SourceUnavailable("ZHAOPIN_COOKIE 为空：智联风控需要登录态")
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124 Safari/537.36"
            ),
            "Cookie": cookie,
            "Referer": f"https://sou.zhaopin.com/?kw={quote(target.title)}",
        }
        rows: list[RawJobRow] = []
        seen_urls: set[str] = set()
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
                    params = {
                        "keyword": keyword,
                        "cityId": "530",
                        "pageIndex": page,
                        "pageSize": min(30, limit),
                    }
                    try:
                        resp = await client.get(
                            _SEARCH, params=params, headers=headers,
                            timeout=settings.collect_request_timeout_s,
                        )
                    except httpx.HTTPError as exc:
                        raise SourceUnavailable(f"智联请求失败: {exc}") from exc
                    if resp.status_code in (401, 403):
                        raise SourceBlocked(f"智联 HTTP {resp.status_code}")
                    if resp.status_code != 200:
                        raise SourceUnavailable(f"智联 HTTP {resp.status_code}")
                    try:
                        payload = resp.json()
                    except ValueError as exc:
                        raise SourceBlocked("智联返回非 JSON（验证页）") from exc
                    if payload.get("isVerification") == 1:
                        raise SourceBlocked("智联触发安全验证")
                    data = payload.get("data") or {}
                    items = data.get("list") or data.get("results") or data.get("positionList") or []
                    if not items:
                        break
                    for item in items:
                        if len(rows) >= limit:
                            break
                        title = _clean(_first(item, "jobName", "positionName", "title", "name"))
                        if not title:
                            continue
                        url = _first(item, "positionUrl", "url", "jobUrl", "detailUrl")
                        source_url = str(url) if url else _SEARCH
                        if source_url in seen_urls:
                            continue
                        seen_urls.add(source_url)
                        salary = _clean(_first(item, "salary", "salaryDesc", "salary60"))
                        low, high = parse_salary(salary)
                        rows.append(
                            RawJobRow(
                                title=title[:200],
                                source_url=source_url,
                                source_domain="fe-api.zhaopin.com",
                                company=_clean(_first(item, "companyName", "company", "companyShortName")),
                                city=_clean(_first(item, "cityName", "city", "workCity")),
                                salary=salary,
                                salary_min_monthly=low,
                                salary_max_monthly=high,
                                industry=_clean(_first(item, "industryName", "industry")),
                                industry_code=target.industry_code,
                                description=_clean(_first(item, "jobDescription", "description", "jobSummary")),
                                requirements=_clean(_first(item, "workingExp", "education")),
                                employment_type="全职",
                                raw_payload={"adapter": "zhaopin", "keyword": keyword},
                            )
                        )
                    if len(rows) >= limit or len(items) < 20:
                        break
        logger.info(
            "Zhaopin collected | target={} | keywords={} | rows={}",
            target.title,
            keywords,
            len(rows),
        )
        return rows[:limit]


__all__ = ["ZhaopinAdapter"]
