"""BOSS直聘浏览器适配器：用真实登录的 Chrome 只读采集岗位（不投递、不打招呼）。

BossHunter 在这里只是**库**：复用它的浏览器门面（Chrome + 本机 CDP 代理）、
页面解析脚本和薪资字体解码；翻页循环、节流、失败分类由本文件自己负责。
它的仪表盘（8686）、SQLite、评分与投递逻辑一概不用。

失败表达沿用采集层约定：
- `SourceUnavailable`：浏览器/依赖不可用，或页面结构变了无法解析（环境问题）；
- `SourceBlocked`：出现验证码、登录失效、访问频繁、请求被拦截（立即停止，不重试、不绕过）。
两类异常都会让任务步骤落 failed，原因写进任务记录，管理端可见。

数据边界：只保留岗位字段；BossHunter 为打招呼采集的 HR 姓名/职位/活跃状态在
`build_row` 阶段丢弃，不进 `raw_payload`。

浏览器与额度（S3）：每次采集开始时按需启动采集专用 Chrome，结束后关闭（出错也关）；
每打开一个岗位详情页消耗 1 个当日额度，额度用完即停止，已抓到的数据照常返回，
停止原因写在 `stop_reason`。
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from loguru import logger

from app.core.job_agent.collect.adapters.registry import register_source
from app.core.job_agent.collect.browser import DailyQuota, DebugChrome, default_daily_quota, default_debug_chrome
from app.core.job_agent.collect.salary import parse_salary
from app.core.job_agent.collect.types import CollectTarget, RawJobRow, SourceBlocked, SourceUnavailable

try:  # 服务器不安装浏览器采集依赖：导入失败时适配器仍可注册，fetch 时明确报“不可用”
    from bosshunter.cities import get_city_code
    from bosshunter.collection.platforms.boss import (
        JS_DETECT_COLLECTION_RISK,
        JS_DISPATCH_LIST_SCROLL,
        JS_EXTRACT_DETAIL,
        JS_EXTRACT_LIST,
        JS_IS_SCROLL_LIST,
        SEARCH_URL,
        decode_boss_text,
        generate_boss_job_id,
    )

    _BOSSHUNTER_AVAILABLE = True
except ImportError:  # pragma: no cover - 取决于运行环境
    get_city_code = None  # type: ignore[assignment]
    JS_DETECT_COLLECTION_RISK = JS_DISPATCH_LIST_SCROLL = JS_IS_SCROLL_LIST = ""
    JS_EXTRACT_DETAIL = JS_EXTRACT_LIST = ""
    SEARCH_URL = ""
    decode_boss_text = None  # type: ignore[assignment]
    generate_boss_job_id = None  # type: ignore[assignment]
    _BOSSHUNTER_AVAILABLE = False

BOSS_HOST = "https://www.zhipin.com"
BOSS_DOMAIN = "www.zhipin.com"
BOSS_DETAIL_PREFIX = "/job_detail/"
NATIONWIDE_CITY_CODE = "100010000"

# 节流：像真人一样翻页。列表页 3–6 秒，详情页 8–20 秒（随机）。
LIST_DELAY_S = (3, 6)
DETAIL_DELAY_S = (8, 20)
RISK_CONFIRM_DELAY_S = 2.0

# 页面风险信号 → 管理端可见的中文原因。任一出现立即停止。
_RISK_REASONS = {
    "captcha": "BOSS 出现验证码",
    "login_required": "BOSS 登录状态已失效，请在采集专用 Chrome 中重新登录",
    "rate_limit": "BOSS 提示访问频繁",
    "blocked": "BOSS 拦截了请求（不代表账号被封）",
}

_PRIVATE_GLYPH = re.compile(r"[\ue000-\uf8ff]")
_HR_FIELDS = ("hr_name", "hr_title", "hr_active")


@dataclass
class BrowserFacade:
    """浏览器门面：生产环境绑定 BossHunter 的 `bosshunter.browser`，测试传入假实现。"""

    ready: Callable[[], bool]
    new_tab: Callable[..., str | None]
    navigate: Callable[[str, str], bool]
    evaluate: Callable[..., Any]
    wait_for_load: Callable[..., bool]
    close_tab: Callable[[str], bool]
    scroll: Callable[..., bool] | None = None


def _bosshunter_facade() -> BrowserFacade:
    """默认门面：`ready()` 会按需拉起本机 CDP 代理；Chrome 需已带调试端口运行。"""
    import bosshunter.browser as bh
    from bosshunter.browser.runtime import ensure_runtime

    return BrowserFacade(
        ready=lambda: _BOSSHUNTER_AVAILABLE and bool(ensure_runtime()),
        new_tab=bh.new_tab,
        navigate=bh.navigate,
        evaluate=bh.evaluate,
        wait_for_load=bh.wait_for_load,
        close_tab=bh.close_tab,
        scroll=bh.scroll,
    )


def _decode(value: Any) -> str:
    text = str(value or "").strip()
    if text and decode_boss_text is not None:
        text = decode_boss_text(text)
    return text


def _json(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None
    return raw


def _city_of(location: str, fallback: str) -> str | None:
    """'广州·天河区' → '广州'；没有就退回搜索城市。"""
    city = location.split("·")[0].strip() if location else ""
    return city or (fallback or None)


def _is_internship(title: str, tags: list[str], recruitment_type: str) -> bool:
    lowered = title.lower()
    return "实习" in title or "intern" in lowered or recruitment_type == "intern" or any("实习" in tag for tag in tags)


def build_row(
    item: dict[str, Any],
    detail: dict[str, Any],
    *,
    target: CollectTarget,
    keyword: str,
    city_code: str,
) -> RawJobRow | None:
    """列表卡片 + 详情页 → RawJobRow。缺少链接/标题/公司/JD 的行返回 None（不写占位数据）。"""
    item = item if isinstance(item, dict) else {}
    detail = detail if isinstance(detail, dict) else {}

    # 链接以列表卡片为准（详情页就是从它打开的）；详情页的 pathname 只作兜底。
    path = _decode(item.get("url") or detail.get("url"))
    if path.startswith(BOSS_HOST):
        path = path[len(BOSS_HOST) :]
    if not path.startswith(BOSS_DETAIL_PREFIX):
        return None
    source_url = f"{BOSS_HOST}{path}"

    title = _decode(detail.get("title") or item.get("title"))[:200]
    company = _decode(detail.get("company") or item.get("company"))[:200]
    jd = _decode(detail.get("jd"))
    if not title or not company or not jd:
        return None

    salary = _decode(detail.get("salary") or item.get("salary"))
    salary_undecoded = bool(salary and _PRIVATE_GLYPH.search(salary))
    if salary_undecoded:
        salary = ""  # 字体没解开时宁可不存，也不存一串乱码数字

    low, high = parse_salary(salary) if salary else (None, None)
    experience = _decode(detail.get("experience") or item.get("experience"))
    education = _decode(detail.get("education") or item.get("education"))
    tags = [_decode(tag) for tag in (item.get("tags") or []) if _decode(tag)]
    requirements = "；".join(
        part
        for part in (f"经验：{experience}" if experience else "", f"学历：{education}" if education else "")
        if part
    )

    job_id = generate_boss_job_id(source_url) if generate_boss_job_id else path
    company_industry = _decode(detail.get("company_industry")) or None
    return RawJobRow(
        title=title,
        source_url=source_url,
        source_domain=BOSS_DOMAIN,
        company=company,
        city=_city_of(_decode(item.get("location")), target.city),
        salary=salary or None,
        salary_min_monthly=low,
        salary_max_monthly=high,
        industry=company_industry,
        industry_code=target.industry_code,
        description=jd,
        requirements=requirements or None,
        employment_type="实习" if _is_internship(title, tags, _decode(detail.get("recruitment_type"))) else "全职",
        raw_payload={
            "adapter": "boss_browser",
            "boss_id": job_id,
            "source_keyword": keyword,
            "city_code": city_code,
            "experience": experience or None,
            "education": education or None,
            "tags": tags,
            "company_size": _decode(detail.get("company_size")) or None,
            "company_industry": company_industry,
            "recruitment_type": _decode(detail.get("recruitment_type")) or None,
            **({"salary_undecoded": True} if salary_undecoded else {}),
        },
    )


@register_source("boss_browser")
class BossBrowserAdapter:
    name = "boss_browser"

    def __init__(
        self,
        *,
        facade: BrowserFacade | None = None,
        chrome: DebugChrome | None = None,
        quota: DailyQuota | None = None,
        sleep: Callable[[float], None] = time.sleep,
        randint: Callable[[int, int], int] = random.SystemRandom().randint,
    ) -> None:
        self._facade = facade
        self._chrome = chrome
        self._quota = quota
        self.sleep = sleep
        self.randint = randint
        #: 最近一次采集提前停止的原因（例如当日额度用完）；正常结束为 None。
        self.stop_reason: str | None = None

    @property
    def facade(self) -> BrowserFacade:
        if self._facade is None:
            self._facade = _bosshunter_facade()
        return self._facade

    @property
    def chrome(self) -> DebugChrome:
        if self._chrome is None:
            self._chrome = default_debug_chrome()
        return self._chrome

    @property
    def quota(self) -> DailyQuota:
        if self._quota is None:
            self._quota = default_daily_quota()
        return self._quota

    async def fetch(self, target: CollectTarget) -> list[RawJobRow]:
        # BossHunter 的浏览器门面是同步的：放进线程，避免卡住事件循环。
        return await asyncio.to_thread(self._collect, target)

    def _collect(self, target: CollectTarget) -> list[RawJobRow]:
        if not _BOSSHUNTER_AVAILABLE:  # 服务器未安装 BossHunter：不构建门面，直接报不可用
            raise SourceUnavailable(
                "采集浏览器不可用：需要在开发机安装 Chrome 与 BossHunter 依赖（见 scripts/dev/setup-host-backend.ps1）"
            )
        try:
            if not self.chrome.open():
                raise SourceUnavailable("采集 Chrome 未能启动，请检查 Chrome 安装与调试端口设置")
            return self._collect_with_browser(target)
        finally:
            # 无论成功、风控停止还是解析失败，都结束这次浏览器使用。
            self.chrome.close()

    def _quota_exhausted(self) -> str:
        return f"已达当日采集上限（{self.quota.limit} 条岗位详情），今天不再采集，明天自动恢复"

    def _collect_with_browser(self, target: CollectTarget) -> list[RawJobRow]:
        if not self.facade.ready():
            raise SourceUnavailable(
                "采集浏览器不可用：需要在开发机安装 Chrome 与 BossHunter 依赖（见 scripts/dev/setup-host-backend.ps1）"
            )
        city_code = NATIONWIDE_CITY_CODE
        if get_city_code is not None:
            city_code = get_city_code(target.city) or NATIONWIDE_CITY_CODE
        search_url = SEARCH_URL.format(keyword=quote(target.title), city_code=city_code)
        limit = max(1, target.max_items)
        logger.info(
            "BOSS browser collect start | keyword={} | city={}({}) | limit={}",
            target.title,
            target.city,
            city_code,
            limit,
        )

        rows: list[RawJobRow] = []
        seen: set[str] = set()
        worker = detail_tab = None
        try:
            if self.quota.exhausted():
                # 一开始就没有额度：直接报原因，连搜索页都不打开。
                raise SourceUnavailable(self._quota_exhausted())
            worker = self.facade.new_tab(search_url, background=True)
            if not worker:
                raise SourceUnavailable("无法打开 BOSS 搜索页")
            for page in range(1, max(1, target.max_pages) + 1):
                if page > 1:
                    if self.facade.evaluate(worker, JS_IS_SCROLL_LIST) is True:
                        self._scroll_more(worker)
                    else:
                        self.facade.navigate(worker, f"{search_url}&page={page}")
                self.sleep(self.randint(*LIST_DELAY_S))
                self.facade.wait_for_load(worker, timeout=10)
                self._raise_if_risk(worker)
                jobs = _json(self.facade.evaluate(worker, JS_EXTRACT_LIST))
                if not isinstance(jobs, list):
                    raise SourceUnavailable("BOSS 列表页无法解析，页面结构可能已变化")
                fresh = [job for job in jobs if isinstance(job, dict) and job.get("url") and job["url"] not in seen]
                if not fresh:
                    break
                for item in fresh:
                    seen.add(item["url"])
                    if not self.quota.take():  # 每打开一个详情页消耗 1 个当日额度
                        self.stop_reason = self._quota_exhausted()
                        logger.warning("BOSS browser collect stopped early | {}", self.stop_reason)
                        return rows
                    detail_url = f"{BOSS_HOST}{item['url']}"
                    if detail_tab is None:
                        detail_tab = self.facade.new_tab(detail_url, background=True)
                        if not detail_tab:
                            raise SourceUnavailable("无法打开 BOSS 详情页")
                    else:
                        self.facade.navigate(detail_tab, detail_url)
                    self.sleep(self.randint(*DETAIL_DELAY_S))
                    self.facade.wait_for_load(detail_tab, timeout=10)
                    self._raise_if_risk(detail_tab)
                    detail = _json(self.facade.evaluate(detail_tab, JS_EXTRACT_DETAIL))
                    if not isinstance(detail, dict):
                        raise SourceUnavailable("BOSS 详情页无法解析，页面结构可能已变化")
                    row = build_row(item, detail, target=target, keyword=target.title, city_code=city_code)
                    if row is None:
                        logger.warning("BOSS 行缺少链接/标题/公司/JD，已跳过 | url={}", item["url"])
                        continue
                    rows.append(row)
                    if len(rows) >= limit:
                        return rows
            return rows
        finally:
            # 只关自己开的标签页；用户的浏览器窗口和其它页面不动。
            for tab in (detail_tab, worker):
                if tab:
                    self.facade.close_tab(tab)

    def _scroll_more(self, tab: str) -> None:
        """滚动列表页不认 page=N：让站点自己的滚动处理器加载下一批。"""
        if self.facade.scroll is None:
            return
        self.facade.scroll(tab, direction="top")
        self.facade.scroll(tab, direction="bottom")
        self.facade.evaluate(tab, JS_DISPATCH_LIST_SCROLL)

    def _raise_if_risk(self, tab: str) -> None:
        """风险信号出现时二次确认（避免瞬时误报），确认后立即停止。"""
        first = self._risk_kind(self.facade.evaluate(tab, JS_DETECT_COLLECTION_RISK))
        if first is None:
            return
        self.sleep(RISK_CONFIRM_DELAY_S)
        signal = self._risk_kind(self.facade.evaluate(tab, JS_DETECT_COLLECTION_RISK))
        if signal is None or signal["kind"] != first["kind"]:
            return
        reason = _RISK_REASONS.get(signal["kind"], "BOSS 检测到风险")
        raise SourceBlocked(f"{reason}，本轮采集已停止（{signal['evidence']}）")

    @staticmethod
    def _risk_kind(raw: Any) -> dict[str, str] | None:
        value = _json(raw)
        if not isinstance(value, dict) or not value.get("risk"):
            return None
        return {"kind": str(value["risk"]), "evidence": str(value.get("evidence") or "unspecified")}


__all__ = [
    "BOSS_DETAIL_PREFIX",
    "BOSS_DOMAIN",
    "BOSS_HOST",
    "BrowserFacade",
    "BossBrowserAdapter",
    "JS_EXTRACT_DETAIL",
    "JS_EXTRACT_LIST",
    "build_row",
]
