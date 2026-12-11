"""BOSS直聘浏览器适配器：用真实登录的 Chrome 只读采集岗位（不投递、不打招呼）。

依赖关系（S4.2 起自给自足）：
    浏览器操作走自研 CDP 客户端（`browser/cdp.py` + `browser/driver.py`），
    页面取证脚本、字体反混淆、风控判定、城市编码都在 `collect/browser/` 下，
    **不再依赖 BossHunter 的任何代码，也不再需要它的 Node 代理（3456）**。
    只借它的设计经验：取证脚本按我们的字段集重写过（上游是 PolyForm 非商业许可，不复制源码）。

失败表达沿用采集层约定：
- `SourceUnavailable`：浏览器/依赖不可用，或页面结构变了无法解析（环境问题）；
- `SourceBlocked`：出现验证码、登录失效、访问频繁、请求被拦截（立即停止，不重试、不绕过）。
两类异常都会让任务步骤落 failed，原因写进任务记录，管理端可见。

数据边界：只保留岗位字段。HR 姓名/职位/活跃状态**在取证脚本里就不读**
（见 `browser/scripts.py`），比"读出来再过滤"更难出错。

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
from pathlib import Path
from typing import Any

from loguru import logger

from app.config import get_settings
from app.core.job_agent.collect.adapters.registry import register_source
from app.core.job_agent.collect.browser import (
    DailyQuota,
    DebugChrome,
    acquire_browser,
    default_daily_quota,
    default_debug_chrome,
    release_browser,
)
from app.core.job_agent.collect.browser.cdp import cookies_for_domain
from app.core.job_agent.collect.browser.cities import NATIONWIDE_CITY_CODE, city_code
from app.core.job_agent.collect.browser.driver import CdpDriver
from app.core.job_agent.collect.browser.font_decode import decode_text, has_private_glyphs
from app.core.job_agent.collect.browser.risk import describe_signal, is_login_page, normalize_risk
from app.core.job_agent.collect.browser.scripts import (
    JS_DETECT_RISK as JS_DETECT_COLLECTION_RISK,
)
from app.core.job_agent.collect.browser.scripts import (
    JS_DISPATCH_LIST_SCROLL,
    JS_EXTRACT_DETAIL,
    JS_EXTRACT_LIST,
    JS_IS_SCROLL_LIST,
    JS_PAGE_URL,
    job_id_from_url,
    public_job_url,
    search_url,
)
from app.core.job_agent.collect.salary import parse_salary, salary_unit_is_inferred
from app.core.job_agent.collect.types import CollectTarget, RawJobRow, SourceBlocked, SourceUnavailable
from app.core.job_agent.tasks.cancel_flags import ensure_running

BOSS_HOST = "https://www.zhipin.com"
BOSS_DOMAIN = "www.zhipin.com"
BOSS_DETAIL_PREFIX = "/job_detail/"

# 节流：像真人一样翻页。列表页 3–6 秒，详情页 8–20 秒（随机）。
LIST_DELAY_S = (3, 6)
DETAIL_DELAY_S = (8, 20)
RISK_CONFIRM_DELAY_S = 2.0
# 列表是客户端渲染的：readyState=complete 之后卡片还可能没铺出来。真空页要等一等再判定，
# 否则一次慢加载就会被误当成"没有更多岗位"，任务静默返回 0 条（真机上出现过）。
LIST_READ_ATTEMPTS = 3
LIST_READ_RETRY_DELAY_S = 1.5

_DIGIT = re.compile(r"\d")


@dataclass
class BrowserFacade:
    """浏览器门面：生产环境由 CDP 驱动填充（`_facade_from_driver`），测试传入假实现。"""

    ready: Callable[[], bool]
    new_tab: Callable[..., str | None]
    navigate: Callable[[str, str], bool]
    evaluate: Callable[..., Any]
    wait_for_load: Callable[..., bool]
    close_tab: Callable[[str], bool]
    scroll: Callable[..., bool] | None = None


def _facade_from_driver(driver: CdpDriver) -> BrowserFacade:
    """把 CDP 驱动包成既有门面的形状。

    适配器只认这 7 个同步动作；将来换成容器内浏览器，也只换 driver，不动适配器。
    """
    return BrowserFacade(
        ready=driver.ready,
        new_tab=driver.new_tab,
        navigate=driver.navigate,
        evaluate=driver.evaluate,
        wait_for_load=driver.wait_for_load,
        close_tab=driver.close_tab,
        scroll=driver.scroll,
    )


def _decode(value: Any) -> str:
    """统一入口：去空白 + 字体反混淆（空值返回空串，不产生 None/NoneType）。"""
    return decode_text(value)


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


def _readable_salary(text: str) -> bool:
    """能读出数字，或明确写着“面议”。只有“元”这类没有数字的文字不算。"""
    return bool(text) and ("面议" in text or _DIGIT.search(text) is not None)


def _resolve_salary(
    list_salary: str, detail_salary: str
) -> tuple[str | None, int | None, int | None, dict[str, Any]]:
    """决定这一行用什么薪资。详情页是普通数字，优先；列表页的数字靠字体对照表翻译。

    返回 `(薪资文字, 月薪下限, 月薪上限, 需要写进 raw_payload 的标记)`。
    - 某一处的薪资残留未翻译的字体符号 → 不采用，标记 `salary_undecoded`；
    - 某一处的薪资没有任何数字（真实试跑里出现过只剩“元”）→ 不采用，标记 `salary_unreadable` 并留下原文；
    - 两处都读出了金额但不一致 → 以详情页为准，标记 `salary_conflict`；
    - 金额的单位是按数量级推断的 → 标记 `salary_unit_inferred`。
    """
    flags: dict[str, Any] = {}
    numeric: list[tuple[str, str, int, int]] = []
    text_fallback: str | None = None
    for source, text in (("detail", detail_salary), ("list", list_salary)):
        if not text:
            continue
        if has_private_glyphs(text):
            flags["salary_undecoded"] = True
            continue
        if not _readable_salary(text):
            flags.setdefault("salary_unreadable", {"source": source, "text": text[:40]})
            continue
        low, high = parse_salary(text)
        if low is None:
            text_fallback = text_fallback if text_fallback is not None else text
            continue
        numeric.append((source, text, low, high))

    if not numeric:
        return text_fallback, None, None, flags
    _source, text, low, high = numeric[0]
    if len(numeric) == 2 and (numeric[0][2], numeric[0][3]) != (numeric[1][2], numeric[1][3]):
        flags["salary_conflict"] = {numeric[1][0]: numeric[1][1], numeric[0][0]: text}
    if salary_unit_is_inferred(text):
        flags["salary_unit_inferred"] = True
    return text, low, high, flags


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
    # 必须规范成**不带查询参数**的公开链接：BOSS 的 href 常带 lid/securityId 这类
    # 会话参数，过期后点开就是 404，展示给用户等于给了个死链。
    raw_path = _decode(item.get("url") or detail.get("url"))
    source_url = public_job_url(raw_path)
    if source_url is None:
        return None

    title = _decode(detail.get("title") or item.get("title"))[:200]
    company = _decode(detail.get("company") or item.get("company"))[:200]
    jd = _decode(detail.get("jd"))
    if not title or not company or not jd:
        return None

    salary, low, high, salary_flags = _resolve_salary(_decode(item.get("salary")), _decode(detail.get("salary")))
    experience = _decode(detail.get("experience") or item.get("experience"))
    education = _decode(detail.get("education") or item.get("education"))
    tags = [_decode(tag) for tag in (item.get("tags") or []) if _decode(tag)]
    requirements = "；".join(
        part
        for part in (f"经验：{experience}" if experience else "", f"学历：{education}" if education else "")
        if part
    )

    job_id = job_id_from_url(source_url) or raw_path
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
            **salary_flags,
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
        driver: CdpDriver | None = None,
    ) -> None:
        self._facade = facade
        self._chrome = chrome
        self._quota = quota
        self._driver = driver
        self.sleep = sleep
        self.randint = randint
        #: 最近一次采集提前停止的原因（例如当日额度用完）；正常结束为 None。
        self.stop_reason: str | None = None

    @property
    def driver(self) -> CdpDriver:
        if self._driver is None:
            self._driver = CdpDriver(self.chrome)
        return self._driver

    @property
    def facade(self) -> BrowserFacade:
        if self._facade is None:
            self._facade = _facade_from_driver(self.driver)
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
        # 浏览器门面是同步的：放进线程，避免卡住事件循环。
        return await asyncio.to_thread(self._collect, target)

    def _collect(self, target: CollectTarget) -> list[RawJobRow]:
        # 单飞 + 取消：先占浏览器（别的任务在跑就直接说清楚谁在占），再开浏览器。
        acquire_browser(target.task_id)
        try:
            ensure_running(target.task_id, "采集开始前")
            if not self.chrome.open():
                raise SourceUnavailable("采集 Chrome 未能启动，请检查 Chrome 安装与调试端口设置")
            ensure_running(target.task_id, "浏览器打开后")
            return self._collect_with_browser(target)
        finally:
            # 无论成功、风控停止还是解析失败，都断开 CDP 连接并结束这次浏览器使用。
            # 先断连接再关浏览器：避免关进程时留下半开的 WebSocket。
            self.driver.close()
            self.chrome.close()
            release_browser(target.task_id)

    def _inject_login_state(self) -> int:
        """把登录态注入浏览器，返回写入条数。

        BOSS 的登录 Cookie 是**会话 Cookie**：浏览器一退出就丢，靠"导入一次写进 profile"
        活不过下一次任务（真机复现：导入后自检能读到 15 个岗位，下一个任务却直接判登录失效）。
        所以每次开浏览器都按文件注入一次；文件不存在就照常采集（宿主已登录时不影响）。
        """
        path = Path(get_settings().collect_browser_cookie_file).expanduser()
        if not path.is_file():
            return 0
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("登录态文件读取失败，本次不注入 | path={} | error={}", path, exc)
            return 0
        cookies = data.get("cookies") if isinstance(data, dict) else data
        if not isinstance(cookies, list):
            return 0
        cleaned = cookies_for_domain([item for item in cookies if isinstance(item, dict)])
        if not cleaned:
            return 0
        injected = self.driver.set_cookies(cleaned) if self.driver is not None else 0
        if injected:
            logger.info("已注入登录态 | 条数={}/{} | 文件={}", injected, len(cleaned), path)
        else:
            logger.warning("登录态注入失败（仍按浏览器现有登录状态采集）| 条数={}", len(cleaned))
        return injected

    def _quota_exhausted(self) -> str:
        return f"已达当日采集上限（{self.quota.limit} 条岗位详情），今天不再采集，明天自动恢复"

    def _collect_with_browser(self, target: CollectTarget) -> list[RawJobRow]:
        if not self.facade.ready():
            raise SourceUnavailable(
                f"采集浏览器不可用：调试端口 {self.driver.port} 上没有 Chrome 调试端点"
                "（确认浏览器已启动，或该端口被别的程序占用）"
            )
        self._inject_login_state()
        code = city_code(target.city)
        if code is None:
            code = NATIONWIDE_CITY_CODE
            logger.warning("城市未收录，回退到全国 | city={} | 可在 browser/cities.py 补一行", target.city)
        search_page = search_url(target.title, code)
        limit = max(1, target.max_items)
        logger.info(
            "BOSS browser collect start | keyword={} | city={}({}) | limit={}",
            target.title,
            target.city,
            code,
            limit,
        )

        rows: list[RawJobRow] = []
        seen: set[str] = set()
        worker = detail_tab = None
        try:
            if self.quota.exhausted():
                # 一开始就没有额度：直接报原因，连搜索页都不打开。
                raise SourceUnavailable(self._quota_exhausted())
            worker = self.facade.new_tab(search_page, background=True)
            if not worker:
                raise SourceUnavailable("无法打开 BOSS 搜索页")
            for page in range(1, max(1, target.max_pages) + 1):
                ensure_running(target.task_id, f"第 {page} 页开始前")
                if page > 1:
                    if self.facade.evaluate(worker, JS_IS_SCROLL_LIST) is True:
                        self._scroll_more(worker)
                    else:
                        self.facade.navigate(worker, search_url(target.title, code, page=page))
                self.sleep(self.randint(*LIST_DELAY_S))
                ensure_running(target.task_id, f"第 {page} 页读取前")
                self.facade.wait_for_load(worker, timeout=10)
                self._raise_if_risk(worker)
                jobs = self._read_list(worker)
                fresh = [job for job in jobs if isinstance(job, dict) and job.get("url") and job["url"] not in seen]
                if not fresh:
                    break
                for item in fresh:
                    ensure_running(target.task_id, "打开下一条详情前")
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
                    ensure_running(target.task_id, "详情页读取前")
                    self.facade.wait_for_load(detail_tab, timeout=10)
                    self._raise_if_risk(detail_tab)
                    detail = _json(self.facade.evaluate(detail_tab, JS_EXTRACT_DETAIL))
                    if not isinstance(detail, dict):
                        raise SourceUnavailable("BOSS 详情页无法解析，页面结构可能已变化")
                    row = build_row(item, detail, target=target, keyword=target.title, city_code=code)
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

    def _read_list(self, tab: str) -> list:
        """读列表卡片；空结果再等一等，真的空才当"没有更多"。

        页面结构变化（脚本报错/返回非列表）仍然立刻报错：那是要人来修的故障，
        不该被当成"这页没岗位"吞掉。
        """
        for attempt in range(LIST_READ_ATTEMPTS):
            jobs = _json(self.facade.evaluate(tab, JS_EXTRACT_LIST))
            if not isinstance(jobs, list):
                raise SourceUnavailable("BOSS 列表页无法解析，页面结构可能已变化")
            if jobs:
                return jobs
            if attempt + 1 < LIST_READ_ATTEMPTS:
                self.sleep(LIST_READ_RETRY_DELAY_S)
        return []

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
        # 登录页上有“验证码登录”字样，会被检测脚本归为验证码；
        # 对使用者必须说成"需要重新登录"（话术在 risk.describe_signal 里统一）。
        raise SourceBlocked(describe_signal(signal, login_page=self._is_login_page(tab)))

    def _is_login_page(self, tab: str) -> bool:
        return is_login_page(self.facade.evaluate(tab, JS_PAGE_URL))

    @staticmethod
    def _risk_kind(raw: Any) -> dict[str, str] | None:
        return normalize_risk(raw)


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
