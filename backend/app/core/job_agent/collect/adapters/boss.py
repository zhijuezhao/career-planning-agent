"""BOSS 直聘适配器（F2）：只读公开搜索 JSON + 登录态 Cookie，不绕验证。"""

from __future__ import annotations

import re

import httpx
from loguru import logger

from app.config import get_settings
from app.core.job_agent.collect.adapters.registry import register_source
from app.core.job_agent.collect.browser.login import cookie_header
from app.core.job_agent.collect.keywords import search_keywords
from app.core.job_agent.collect.salary import parse_salary
from app.core.job_agent.collect.types import CollectTarget, RawJobRow, SourceBlocked, SourceUnavailable

_SEARCH = "https://www.zhipin.com/wapi/zpgeek/search/joblist.json"
_DETAIL = "https://www.zhipin.com/job_detail/{jid}.html"


def _clean(value: object) -> str | None:
    text = re.sub(r"<[^>]+>", "\n", str(value or ""))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text or None


@register_source("boss")
class BossAdapter:
    name = "boss"

    async def fetch(self, target: CollectTarget) -> list[RawJobRow]:
        settings = get_settings()
        cookie = (settings.boss_cookie or "").strip()
        if not cookie:
            # 登录窗口导出的 Cookie 文件是同一份凭证，接口采集也直接用它，
            # 别让人为了"接口方式"再手动粘一次 BOSS_COOKIE。
            cookie = cookie_header()
        if not cookie:
            raise SourceUnavailable(
                "BOSS 登录态为空：点管理端「登录 BOSS」弹一次窗，登录后采集会自动带上 Cookie"
            )
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124 Safari/537.36"
            ),
            "Cookie": cookie,
            "Referer": "https://www.zhipin.com/",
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
                        "query": keyword,
                        "city": "100010000",
                        "page": page,
                        "pageSize": min(30, limit),
                    }
                    try:
                        resp = await client.get(
                            _SEARCH, params=params, headers=headers,
                            timeout=settings.collect_request_timeout_s,
                        )
                    except httpx.HTTPError as exc:
                        raise SourceUnavailable(f"BOSS 请求失败: {exc}") from exc
                    if resp.status_code != 200:
                        raise SourceBlocked(f"BOSS HTTP {resp.status_code}")
                    try:
                        payload = resp.json()
                    except ValueError as exc:
                        raise SourceBlocked("BOSS 返回非 JSON（验证页）") from exc
                    if payload.get("code") != 0:
                        raise SourceBlocked(
                            f"BOSS 风控 code={payload.get('code')} msg={payload.get('message')}"
                        )
                    items = (payload.get("zpData") or {}).get("jobList") or []
                    if not items:
                        break
                    for item in items:
                        if len(rows) >= limit:
                            break
                        title = _clean(item.get("jobName"))
                        if not title:
                            continue
                        salary = _clean(item.get("salaryDesc"))
                        low, high = parse_salary(salary)
                        jid = str(item.get("encryptJobId") or item.get("securityId") or "")
                        source_url = _DETAIL.format(jid=jid) if jid else _SEARCH
                        if source_url in seen_urls:
                            continue
                        seen_urls.add(source_url)
                        rows.append(
                            RawJobRow(
                                title=title[:200],
                                source_url=source_url,
                                source_domain="www.zhipin.com",
                                company=_clean(item.get("brandName")),
                                city=_clean(item.get("cityName")),
                                salary=salary,
                                salary_min_monthly=low,
                                salary_max_monthly=high,
                                industry=_clean(item.get("brandIndustry")),
                                industry_code=target.industry_code,
                                description=_clean(item.get("jobDescription")),
                                requirements=_clean(item.get("skills")),
                                employment_type="全职",
                                raw_payload={
                                    "adapter": "boss",
                                    "keyword": keyword,
                                    "labels": item.get("jobLabels"),
                                },
                            )
                        )
                    if len(rows) >= limit or len(items) < 20:
                        break
        logger.info(
            "BOSS collected | target={} | keywords={} | rows={}",
            target.title,
            keywords,
            len(rows),
        )
        return rows[:limit]


__all__ = ["BossAdapter"]
