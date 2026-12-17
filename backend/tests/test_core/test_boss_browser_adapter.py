"""boss_browser 适配器：只靠假浏览器验证合同，不连真实站点。

每个用例对应一个必须能被证伪的错误实现：
- HR 字段泄漏进 raw_payload；
- 风控信号出现后仍继续翻页/打开详情；
- 浏览器不可用时仍然去开标签页；
- 缺 URL / 缺 JD 的行被写入；
- 行数超过 max_items、翻页间隔不在人类范围内；
- 采集结束后标签页没有关闭。
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from app.core.job_agent.collect.adapters import boss_browser
from app.core.job_agent.collect.adapters.boss_browser import (
    BossBrowserAdapter,
    BrowserFacade,
    build_row,
)
from app.core.job_agent.collect.adapters.registry import get_source
from app.core.job_agent.collect.browser import DailyQuota, acquire_browser, browser_owner, release_browser
from app.core.job_agent.collect.browser.driver import CdpDriver
from app.core.job_agent.collect.types import CollectTarget, RawJobRow, SourceBlocked, SourceUnavailable
from app.core.job_agent.tasks.cancel_flags import TaskCancelled, clear_cancel, request_cancel

LIST_ITEM = {
    "title": "前端开发工程师",
    "salary": "15-25K",
    "experience": "3-5年",
    "education": "本科",
    "tags": ["3-5年", "本科"],
    "company": "示例科技",
    "location": "广州·天河区",
    "url": "/job_detail/abc123.html",
}
DETAIL = {
    "title": "前端开发工程师",
    "salary": "15-25K",
    "experience": "3-5年",
    "education": "本科",
    "jd": "负责 Web 前端开发，熟悉 React，本科及以上学历。" * 3,
    "company": "示例科技",
    "company_size": "100-499人",
    "company_industry": "互联网",
    "recruitment_type": "experienced",
    "hr_name": "张三",
    "hr_title": "招聘经理",
    "hr_active": "在线",
    "url": "/job_detail/abc123.html",
}


class FakeFacade(BrowserFacade):
    """按调用顺序返回预设的 evaluate 结果，并记录所有浏览器动作。"""

    def __init__(
        self,
        *,
        ready: bool = True,
        results: list[Any] | None = None,
        tab_results: list[str | None] | None = None,
        with_scroll: bool = False,
        screenshot: Any = None,
    ):
        self.is_ready = ready
        self.results = list(results or [])
        self.tab_results = list(tab_results or [])
        self.actions: list[tuple[str, Any]] = []
        self.tabs: list[str] = []  # new_tab 实际返回的标签编号（开不出来返回 None 的不计）
        self.delays: list[float] = []
        super().__init__(
            ready=lambda: self._ready(),
            new_tab=lambda url, background=False: self._new_tab(url),
            navigate=lambda target, url: self._navigate(target, url),
            evaluate=lambda target, expression, timeout=30: self._evaluate(target, expression),
            wait_for_load=lambda target, timeout=10: True,
            close_tab=lambda target: self._close(target),
            scroll=self._scroll if with_scroll else None,
            screenshot=screenshot,
        )

    def _ready(self) -> bool:
        self.actions.append(("ready", None))
        return self.is_ready

    def _new_tab(self, url: str) -> str | None:
        self.actions.append(("new_tab", url))
        tab = self.tab_results.pop(0) if self.tab_results else f"tab{len(self.actions)}"
        if tab:
            self.tabs.append(tab)
        return tab

    def _scroll(self, target: str, y: int = 0, direction: str = "") -> bool:
        self.actions.append(("scroll", (target, direction)))
        return True

    def _navigate(self, target: str, url: str) -> bool:
        self.actions.append(("navigate", (target, url)))
        return True

    def _evaluate(self, target: str, expression: str) -> Any:
        self.actions.append(("evaluate", expression[:24]))
        return self.results.pop(0) if self.results else None

    def _close(self, target: str) -> bool:
        self.actions.append(("close_tab", target))
        return True

    def opened_tabs(self) -> list[str]:
        """新开的标签页编号（不含关闭记录）。"""
        return list(self.tabs)

    def record_sleep(self, seconds: float) -> None:
        self.delays.append(seconds)


def _ok_sequence(items: list[dict], detail: dict | None = None, second_page: bool = True) -> list[Any]:
    """一次正常采集的 evaluate 返回序列：风险检测 → 列表 → (风险检测 → 详情) * n。

    `second_page=True` 时追加第 2 页：非滚动列表、无风险、没有新岗位。
    """
    seq: list[Any] = [json.dumps({"risk": None}), json.dumps(items)]
    for _ in items:
        seq.append(json.dumps({"risk": None}))
        seq.append(json.dumps(detail or DETAIL))
    if second_page:
        # 第 2 页没有新岗位：空读要连读 3 次才会被当成"真的没有更多"
        seq += [False, json.dumps({"risk": None}), json.dumps([]), json.dumps([]), json.dumps([])]
    return seq


def _target(**overrides: Any) -> CollectTarget:
    base = {"task_id": 1, "industry_code": "internet_it", "title": "前端", "max_items": 10, "max_pages": 2}
    return CollectTarget(**{**base, **overrides})


def _adapter(
    facade: FakeFacade,
    *,
    chrome: FakeChrome | None = None,
    quota: DailyQuota | None = None,
) -> BossBrowserAdapter:
    return BossBrowserAdapter(
        facade=facade,
        chrome=chrome or FakeChrome(),
        quota=quota,
        sleep=facade.record_sleep,
        randint=lambda lo, hi: (lo + hi) / 2,
    )


class FakeChrome:
    """记录「打开/关闭浏览器」的时刻；`log` 传入门面的动作表以比较先后顺序。"""

    def __init__(self, log: list[tuple[str, Any]] | None = None, *, ready: bool = True) -> None:
        self.log = log if log is not None else []
        self.ready_result = ready
        self.opens = self.closes = 0

    def open(self) -> bool:
        self.opens += 1
        self.log.append(("chrome_open", None))
        return self.ready_result

    def close(self) -> None:
        self.closes += 1
        self.log.append(("chrome_close", None))

    def is_ready(self) -> bool:
        return self.ready_result


# ── build_row（纯函数）────────────────────────────────────────────────────────


def test_build_row_maps_fields_and_drops_hr_info() -> None:
    row = build_row(LIST_ITEM, DETAIL, target=_target(), keyword="前端", city_code="101280100")

    assert row is not None
    assert row.source_url == "https://www.zhipin.com/job_detail/abc123.html"
    assert row.source_domain == "www.zhipin.com"
    assert (row.salary_min_monthly, row.salary_max_monthly) == (15000, 25000)
    assert row.city == "广州"
    assert row.company == "示例科技"
    assert row.industry_code == "internet_it"
    assert row.employment_type == "全职"
    leaked = {key for key in row.raw_payload if key.startswith("hr_")}
    assert leaked == set(), f"HR 字段不得入库: {leaked}"
    assert row.raw_payload["adapter"] == "boss_browser"
    assert row.raw_payload["source_keyword"] == "前端"


def test_build_row_marks_internship_from_title_or_tags() -> None:
    intern = {**LIST_ITEM, "title": "前端实习生"}
    row = build_row(intern, {**DETAIL, "title": "前端实习生"}, target=_target(), keyword="x", city_code="1")
    assert row is not None and row.employment_type == "实习"


@pytest.mark.parametrize(
    ("item_patch", "detail_patch"),
    [
        ({"url": ""}, {"url": ""}),
        ({"url": "https://evil.example.com/job_detail/x.html"}, {}),
        ({"url": "/user/recommend.html"}, {}),
        ({}, {"jd": ""}),
        ({"title": ""}, {"title": ""}),
        ({"company": ""}, {"company": ""}),
    ],
)
def test_build_row_rejects_rows_missing_url_jd_or_identity(item_patch: dict, detail_patch: dict) -> None:
    item = {**LIST_ITEM, **item_patch}
    detail = {**DETAIL, **detail_patch}
    assert build_row(item, detail, target=_target(), keyword="x", city_code="1") is None


def test_build_row_never_keeps_undecodable_salary() -> None:
    # \ue100 起的私有区字符不在 BOSS 静态数字表（\ue031–\ue03a）里，模拟字体没解开
    item = {**LIST_ITEM, "salary": "\ue100\ue101-\ue102K"}
    row = build_row(item, {**DETAIL, "salary": "\ue100\ue101-\ue102K"}, target=_target(), keyword="x", city_code="1")
    assert row is not None
    assert row.salary is None and row.salary_min_monthly is None
    assert row.raw_payload.get("salary_undecoded") is True


# ── build_row：薪资取值顺序、无数字兜底、两处交叉核对、单位推断 ───────────────


def _salary(item_salary: Any, detail_salary: Any) -> RawJobRow:
    row = build_row(
        {**LIST_ITEM, "salary": item_salary},
        {**DETAIL, "salary": detail_salary},
        target=_target(),
        keyword="x",
        city_code="1",
    )
    assert row is not None
    return row


def test_build_row_prefers_the_detail_page_salary() -> None:
    # 详情页是普通数字（可信），列表页是字体符号经静态表翻译的结果
    # “15-25K”：1→E032、5→E036、2→E033（静态表 E031+n → 数字 n）
    row = _salary("\ue032\ue036-\ue033\ue036K", "15-25K")
    assert (row.salary, row.salary_min_monthly, row.salary_max_monthly) == ("15-25K", 15000, 25000)
    assert "salary_conflict" not in row.raw_payload


def test_build_row_falls_back_to_the_list_salary_when_detail_has_none() -> None:
    row = _salary("15-25K", "")
    assert (row.salary, row.salary_min_monthly, row.salary_max_monthly) == ("15-25K", 15000, 25000)


def test_build_row_never_stores_a_salary_without_digits() -> None:
    # 真实试跑里出现过：详情页薪资取出来只有“元”，没有任何数字
    row = _salary("15-25K", "元")
    assert row.salary == "15-25K", "详情页读不出数字时改用列表页能读出的薪资"
    assert (row.salary_min_monthly, row.salary_max_monthly) == (15000, 25000)
    assert row.raw_payload.get("salary_unreadable") == {"source": "detail", "text": "元"}


def test_build_row_leaves_salary_empty_when_no_page_yields_digits() -> None:
    row = _salary("元", "元")
    assert row.salary is None, "没有数字的薪资文字不能原样入库（否则会被筛掉且无法排查）"
    assert row.salary_min_monthly is None and row.salary_max_monthly is None
    assert row.raw_payload.get("salary_unreadable") == {"source": "detail", "text": "元"}
    assert "salary_undecoded" not in row.raw_payload


def test_build_row_keeps_negotiable_salary_as_is() -> None:
    row = _salary("", "面议")
    assert row.salary == "面议" and row.salary_min_monthly is None
    assert "salary_unreadable" not in row.raw_payload


def test_build_row_trusts_the_detail_page_when_two_salaries_disagree() -> None:
    # 列表页数字靠静态对照表翻译，对照表过期时会翻出错数字；详情页是普通数字
    row = _salary("18-30K", "15-25K")
    assert (row.salary_min_monthly, row.salary_max_monthly) == (15000, 25000)
    assert row.raw_payload.get("salary_conflict") == {"list": "18-30K", "detail": "15-25K"}


def test_build_row_does_not_flag_a_conflict_when_the_list_salary_is_not_decodable() -> None:
    row = _salary("\ue100-\ue101K", "15-25K")
    assert (row.salary_min_monthly, row.salary_max_monthly) == (15000, 25000)
    assert "salary_conflict" not in row.raw_payload


def test_build_row_marks_a_salary_whose_unit_was_inferred() -> None:
    row = _salary("", "8-12")
    assert (row.salary_min_monthly, row.salary_max_monthly) == (8000, 12000)
    assert row.raw_payload.get("salary_unit_inferred") is True
    row = _salary("", "8-12K")
    assert "salary_unit_inferred" not in row.raw_payload


def test_an_unreadable_salary_does_not_get_rejected_by_the_gate() -> None:
    from app.core.job_agent.collect.gates import screen

    ok, code, _ = screen(_salary("元", "元"))
    assert ok and code is None, f"读不出薪资的岗位应按“薪资未知”放行，而不是被丢弃：{code}"


# ── fetch（用假浏览器）───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_fetch_returns_rows_closes_tabs_and_sleeps_like_a_human() -> None:
    second = {**LIST_ITEM, "url": "/job_detail/def456.html", "title": "前端开发"}
    no_url = {**LIST_ITEM, "url": ""}
    # no_url 在列表阶段就被过滤、不会打开详情页，所以详情序列只按 2 个有效岗位准备
    results = _ok_sequence([LIST_ITEM, second])
    results[1] = json.dumps([LIST_ITEM, second, no_url])
    facade = FakeFacade(results=results)

    rows = await _adapter(facade).fetch(_target())

    assert [row.source_url.rsplit("/", 1)[-1] for row in rows] == ["abc123.html", "def456.html"]
    # 共 4 次人类节流等待：第 1 页列表、2 个详情、第 2 页列表；外加 2 次空读重试等待
    list_delays = [delay for delay in facade.delays if 3 <= delay <= 6]
    detail_delays = [delay for delay in facade.delays if 8 <= delay <= 20]
    retry_delays = [delay for delay in facade.delays if delay == 1.5]
    assert len(facade.delays) == 6, facade.delays
    assert len(list_delays) == 2, facade.delays  # 列表页 3–6 秒
    assert len(detail_delays) == 2, facade.delays  # 详情页 8–20 秒
    assert len(retry_delays) == 2, "第 2 页是空的：要等 1.5 秒再读一次"
    assert len(facade.delays) == len(list_delays) + len(detail_delays) + len(retry_delays)
    opened = facade.opened_tabs()
    closed = [a for kind, a in facade.actions if kind == "close_tab"]
    assert opened and sorted(opened) == sorted(closed), "自己开的标签页必须全部关闭"


@pytest.mark.asyncio
async def test_an_empty_list_is_retried_before_concluding_there_are_no_jobs() -> None:
    """真机出现过：readyState 已 complete，但卡片还没铺出来 → 被当成"没有岗位"，静默 0 条。"""
    facade = FakeFacade(
        results=[
            json.dumps({"risk": None}),
            json.dumps([]),
            json.dumps([]),
            json.dumps([LIST_ITEM]),
            json.dumps({"risk": None}),
            json.dumps(DETAIL),
            False,
            json.dumps({"risk": None}),
            json.dumps([LIST_ITEM]),
        ]
    )

    rows = await _adapter(facade).fetch(_target())

    assert len(rows) == 1, "慢加载后铺出来的卡片必须被抓到"
    assert facade.delays.count(1.5) == 2, f"两次空读各等一次再读：{facade.delays}"


@pytest.mark.asyncio
async def test_a_permanently_empty_list_returns_nothing_and_costs_no_quota(tmp_path) -> None:
    # 三页都能读到空：当成真的没有岗位，不报错、不打开详情页、不消耗额度。
    facade = FakeFacade(
        results=[
            json.dumps({"risk": None}),
            json.dumps([]),
            json.dumps([]),
            json.dumps([]),
            False,
            json.dumps({"risk": None}),
            json.dumps([]),
            json.dumps([]),
            json.dumps([]),
        ]
    )
    quota = _quota(tmp_path, 10)

    rows = await _adapter(facade, quota=quota).fetch(_target())

    assert rows == []
    assert quota.used() == 0, "没读到岗位就不该消耗额度"
    assert [a for a in facade.actions if a[0] == "new_tab" and "job_detail" in str(a[1])] == []


@pytest.mark.asyncio
async def test_fetch_searches_alias_keywords_with_shared_page_cap(tmp_path) -> None:
    """带 aliases 时：主名搜完接着搜别名，总页数/时间预算/额度仍共用同一套上限。"""
    second = {**LIST_ITEM, "url": "/job_detail/def456.html", "title": "网页前端开发"}
    second_detail = {**DETAIL, "title": "网页前端开发", "url": "/job_detail/def456.html"}
    results = [
        json.dumps({"risk": None}),
        json.dumps([LIST_ITEM]),
        json.dumps({"risk": None}),
        json.dumps(DETAIL),
        False,  # 第 1 个关键词第 2 页：非滚动列表 → 跳页
        json.dumps({"risk": None}),
        json.dumps([]),
        json.dumps([]),
        json.dumps([]),  # 第 2 页真的空 → 结束该关键词
        json.dumps({"risk": None}),  # 第 2 个关键词（别名）第 1 页
        json.dumps([second]),
        json.dumps({"risk": None}),
        json.dumps(second_detail),
    ]
    facade = FakeFacade(results=results)
    quota = _quota(tmp_path, 10)

    rows = await _adapter(facade, quota=quota).fetch(
        _target(title="Web前端", aliases=["网页前端", "H5前端"], max_pages=3)
    )

    assert [row.source_url.rsplit("/", 1)[-1] for row in rows] == ["abc123.html", "def456.html"]
    assert [row.raw_payload["source_keyword"] for row in rows] == ["Web前端", "网页前端"]
    navigations = [
        action[1][1]
        for action in facade.actions
        if action[0] == "navigate" and "/job_detail/" not in str(action[1][1])
    ]
    # 主名翻第 2 页 + 别名回到第 1 页；总共只用了 3 页（max_pages），第 3 个关键词没再搜
    assert len(navigations) == 2, navigations
    assert "page=2" in navigations[0]
    assert "page=" not in navigations[1]
    # 两个关键词共消耗 2 条详情额度
    assert quota.used() == 2


@pytest.mark.asyncio
async def test_fetch_respects_max_items() -> None:
    items = [{**LIST_ITEM, "url": f"/job_detail/j{i}.html"} for i in range(5)]
    facade = FakeFacade(results=_ok_sequence(items))
    rows = await _adapter(facade).fetch(_target(max_items=2))
    assert len(rows) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("risk", "fragment"),
    [
        ("captcha", "验证码"),
        ("login_required", "登录"),
        ("rate_limit", "频繁"),
        ("blocked", "拦截"),
        ("something_new", "检测到风险"),  # 未知信号也必须停下来
    ],
)
async def test_fetch_stops_immediately_on_risk_signal(risk: str, fragment: str) -> None:
    # 搜索页一打开就出现风险信号；二次确认仍是同一信号才会停止
    facade = FakeFacade(results=[json.dumps({"risk": risk, "evidence": "unit"})] * 2)
    with pytest.raises(SourceBlocked, match=fragment) as caught:
        await _adapter(facade).fetch(_target())
    assert "unit" in str(caught.value), "失败原因里要带上页面证据，方便排查"
    assert len(facade.delays) == 2 and facade.delays[-1] == 2.0, "风险信号要先等 2 秒再复查一次"
    assert not [a for a in facade.actions if a[0] == "navigate" and "job_detail" in str(a[1])]
    assert facade.opened_tabs() == ["tab2"]
    assert ("close_tab", "tab2") in facade.actions


@pytest.mark.asyncio
async def test_fetch_stops_on_risk_signal_at_detail_page() -> None:
    facade = FakeFacade(
        results=[
            json.dumps({"risk": None}),
            json.dumps([LIST_ITEM]),
            json.dumps({"risk": "captcha", "evidence": "unit"}),
            json.dumps({"risk": "captcha", "evidence": "unit"}),
        ]
    )
    with pytest.raises(SourceBlocked, match="验证码"):
        await _adapter(facade).fetch(_target())
    # 详情页风险出现后不得再解析详情
    assert ("evaluate", boss_browser.JS_EXTRACT_DETAIL[:24]) not in facade.actions


@pytest.mark.asyncio
async def test_fetch_reports_a_expired_login_instead_of_a_captcha() -> None:
    # 真实情况：未登录时搜索页被跳到 /web/user/，页面文字里有“验证码登录”，
    # BossHunter 的检测脚本因此把它归为 captcha。对使用者必须说“需要重新登录”。
    facade = FakeFacade(
        results=[json.dumps({"risk": "captcha", "evidence": "captcha_page"})] * 2 + ["https://www.zhipin.com/web/user/"]
    )
    with pytest.raises(SourceBlocked, match="登录") as caught:
        await _adapter(facade).fetch(_target())
    assert "验证码" not in str(caught.value), "登录页不能报成验证码，否则使用者会去等一个不存在的验证码"
    assert "重新登录" in str(caught.value)
    assert not [a for a in facade.actions if a[0] == "navigate" and "job_detail" in str(a[1])]
    assert sorted(facade.opened_tabs()) == sorted(a for kind, a in facade.actions if kind == "close_tab")


@pytest.mark.asyncio
async def test_blocked_collect_saves_a_screenshot_next_to_the_cookie_file(tmp_path, monkeypatch) -> None:
    """无窗口模式下"被拦"没有画面可看：必须留一张截图，否则管理员只能猜。"""
    from types import SimpleNamespace

    from app.core.job_agent.collect.adapters import boss_browser as module

    cookie_file = tmp_path / ".state" / "boss_cookies.json"
    monkeypatch.setattr(
        module,
        "get_settings",
        lambda: SimpleNamespace(
            collect_browser_cookie_file=str(cookie_file),
            collect_browser_risk_lock_file=str(tmp_path / ".state" / "boss_risk_lock.json"),
        ),
    )
    facade = FakeFacade(
        results=[json.dumps({"risk": "captcha", "evidence": "captcha_element"})] * 2
        + ["https://www.zhipin.com/web/geek/job"],
        screenshot=lambda target: b"\x89PNG-fake",
    )

    with pytest.raises(SourceBlocked) as caught:
        await _adapter(facade).fetch(_target())

    shot = tmp_path / ".state" / "boss_blocked_captcha.png"
    assert shot.is_file(), "风险截图必须落盘"
    assert shot.read_bytes() == b"\x89PNG-fake"
    assert str(shot.resolve()) in str(caught.value), "错误信息要告诉人去哪儿看截图"


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["https://www.zhipin.com/web/user/?ka=header-login", "https://www.zhipin.com/web/user"])
async def test_fetch_treats_every_login_page_url_as_expired_login(url: str) -> None:
    facade = FakeFacade(results=[json.dumps({"risk": "captcha", "evidence": "captcha_page"})] * 2 + [url])
    with pytest.raises(SourceBlocked, match="重新登录"):
        await _adapter(facade).fetch(_target())


@pytest.mark.asyncio
async def test_fetch_keeps_reporting_a_real_captcha_as_a_captcha() -> None:
    # 页面地址不是登录页：仍按验证码处理，不得被改判成"需要重新登录"
    # （尾巴里提示的"宿主机登录桥没运行"是弹窗救援的话术，不算改判）
    facade = FakeFacade(
        results=[json.dumps({"risk": "captcha", "evidence": "captcha_page"})] * 2
        + ["https://www.zhipin.com/web/geek/jobs?query=%E5%89%8D%E7%AB%AF"]
    )
    with pytest.raises(SourceBlocked, match="验证码") as caught:
        await _adapter(facade).fetch(_target())
    text = str(caught.value)
    assert "重新登录" not in text
    assert "登录失效" not in text
    assert "没能自动弹窗" in text


@pytest.mark.asyncio
async def test_fetch_ignores_a_risk_signal_that_does_not_repeat() -> None:
    # 首次检测到信号、二次确认消失：视为瞬时误报，继续采集
    facade = FakeFacade(
        results=[
            json.dumps({"risk": "captcha", "evidence": "unit"}),
            json.dumps({"risk": None}),
            json.dumps([]),
            json.dumps([]),
            json.dumps([]),
        ]
    )
    assert await _adapter(facade).fetch(_target()) == []


@pytest.mark.asyncio
async def test_fetch_raises_unavailable_when_browser_not_ready() -> None:
    facade = FakeFacade(ready=False)
    with pytest.raises(SourceUnavailable, match="浏览器"):
        await _adapter(facade).fetch(_target())
    assert not [a for a in facade.actions if a[0] == "new_tab"]


@pytest.mark.asyncio
async def test_fetch_raises_unavailable_when_list_cannot_be_parsed() -> None:
    # 风险检测通过，但列表解析返回了非 JSON（页面结构变了）
    facade = FakeFacade(results=[json.dumps({"risk": None}), "<html>not json</html>"])
    with pytest.raises(SourceUnavailable, match="结构"):
        await _adapter(facade).fetch(_target())
    assert facade.opened_tabs() == ["tab2"]
    assert ("close_tab", "tab2") in facade.actions


@pytest.mark.asyncio
async def test_fetch_returns_empty_when_search_has_no_jobs() -> None:
    facade = FakeFacade(results=[json.dumps({"risk": None})] + [json.dumps([])] * 3)
    assert await _adapter(facade).fetch(_target()) == []


@pytest.mark.asyncio
async def test_fetch_closes_tabs_even_when_detail_parse_crashes() -> None:
    facade = FakeFacade(
        results=[json.dumps({"risk": None}), json.dumps([LIST_ITEM]), json.dumps({"risk": None})]
    )  # 详情结果缺失 → evaluate 返回 None
    with pytest.raises(SourceUnavailable):
        await _adapter(facade).fetch(_target())
    assert sorted(facade.opened_tabs()) == sorted(a for kind, a in facade.actions if kind == "close_tab")


def test_adapter_is_registered_under_boss_browser() -> None:
    assert get_source("boss_browser").name == "boss_browser"


# ── 边界：翻页上限、去重、滚动列表、标签页开不出来、依赖缺失 ─────────────────


@pytest.mark.asyncio
async def test_fetch_never_goes_beyond_max_pages() -> None:
    facade = FakeFacade(results=_ok_sequence([LIST_ITEM], second_page=False))
    await _adapter(facade).fetch(_target(max_pages=1))
    navigations = [a for a in facade.actions if a[0] == "navigate"]
    # 首个详情页是新开标签（不是跳转）；max_pages=1 时不得再请求第 2 页
    assert navigations == []
    assert ("new_tab", "https://www.zhipin.com/job_detail/abc123.html") in facade.actions
    assert not any(a == ("evaluate", boss_browser.JS_IS_SCROLL_LIST[:24]) for a in facade.actions)


@pytest.mark.asyncio
async def test_fetch_does_not_revisit_a_url_repeated_on_later_pages() -> None:
    # 第 2 页又返回了同一个岗位：不能再开一次详情
    facade = FakeFacade(
        results=[
            *_ok_sequence([LIST_ITEM], second_page=False),
            False,
            json.dumps({"risk": None}),
            json.dumps([LIST_ITEM]),
        ]
    )
    rows = await _adapter(facade).fetch(_target())
    assert len(rows) == 1
    assert sum(1 for a in facade.actions if a[0] == "navigate" and "job_detail" in str(a[1])) == 0


@pytest.mark.asyncio
async def test_fetch_uses_scrolling_instead_of_page_url_for_scroll_lists() -> None:
    # 滚动后适配器会调用一次站点自己的滚动脚本，所以预设里多放一个占位返回
    facade = FakeFacade(
        with_scroll=True,
        results=_ok_sequence([LIST_ITEM], second_page=False)
        + [True, None, json.dumps({"risk": None}), json.dumps([]), json.dumps([]), json.dumps([])],
    )
    await _adapter(facade).fetch(_target())
    assert not [a for a in facade.actions if a[0] == "navigate" and "page=2" in str(a[1])]
    directions = [a[1][1] for a in facade.actions if a[0] == "scroll"]
    assert directions == ["top", "bottom"]


@pytest.mark.asyncio
async def test_fetch_raises_unavailable_when_search_tab_cannot_be_opened() -> None:
    facade = FakeFacade(tab_results=[None], results=_ok_sequence([]))
    with pytest.raises(SourceUnavailable, match="搜索页"):
        await _adapter(facade).fetch(_target())
    assert not [a for a in facade.actions if a[0] == "evaluate"]


@pytest.mark.asyncio
async def test_fetch_closes_search_tab_when_detail_tab_cannot_be_opened() -> None:
    facade = FakeFacade(tab_results=["tab_search", None], results=_ok_sequence([LIST_ITEM], second_page=False))
    with pytest.raises(SourceUnavailable, match="详情页"):
        await _adapter(facade).fetch(_target())
    assert ("close_tab", "tab_search") in facade.actions


@pytest.mark.asyncio
async def test_fetch_reports_unavailable_when_no_cdp_endpoint_on_the_port() -> None:
    # 端口是开的，但对面没有 Chrome 调试端点（或对面不是 Chrome）：
    # 必须给一句能照着做的原因，而且不得去开标签页。
    facade = FakeFacade(ready=False)
    chrome = FakeChrome()
    with pytest.raises(SourceUnavailable, match="调试端口"):
        await BossBrowserAdapter(sleep=lambda _s: None, chrome=chrome, facade=facade).fetch(_target())
    assert not [a for a in facade.actions if a[0] == "new_tab"], "端点不可用时不得开标签页"


# ── S3：Chrome 会话与当日上限 ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_fetch_opens_chrome_before_the_browser_and_closes_it_afterwards() -> None:
    facade = FakeFacade(results=_ok_sequence([LIST_ITEM], second_page=False))
    chrome = FakeChrome(log=facade.actions)

    rows = await _adapter(facade, chrome=chrome).fetch(_target(max_pages=1))

    assert len(rows) == 1
    kinds = [kind for kind, _ in facade.actions]
    assert kinds.index("chrome_open") < kinds.index("ready"), "浏览器就绪之前 Chrome 必须已经启动"
    assert kinds[-1] == "chrome_close", "采集结束后必须关闭采集会话"
    assert (chrome.opens, chrome.closes) == (1, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "results, error",
    [
        ([json.dumps({"risk": "captcha", "evidence": "u"})] * 2, SourceBlocked),  # 风控停止
        ([json.dumps({"risk": None}), "<html>"], SourceUnavailable),  # 页面解析失败
    ],
)
async def test_fetch_closes_chrome_even_when_collection_fails(results: list, error: type) -> None:
    facade = FakeFacade(results=results)
    chrome = FakeChrome()
    with pytest.raises(error):
        await _adapter(facade, chrome=chrome).fetch(_target())
    assert (chrome.opens, chrome.closes) == (1, 1), "出错时同样必须关闭采集会话"


@pytest.mark.asyncio
async def test_fetch_raises_unavailable_when_chrome_cannot_start() -> None:
    facade = FakeFacade(results=_ok_sequence([LIST_ITEM]))
    chrome = FakeChrome(ready=False)
    with pytest.raises(SourceUnavailable, match="Chrome"):
        await _adapter(facade, chrome=chrome).fetch(_target())
    assert facade.actions == [], "Chrome 起不来时不得触碰浏览器门面"
    assert chrome.closes == 1, "打开失败也要走一次关闭，保证不留下占用"


def _quota(tmp_path, limit: int) -> DailyQuota:
    return DailyQuota(tmp_path / "quota.json", limit=limit, today=lambda: "2026-12-09")


@pytest.mark.asyncio
async def test_fetch_stops_opening_detail_pages_once_the_daily_cap_is_used_up(tmp_path) -> None:
    items = [{**LIST_ITEM, "url": f"/job_detail/j{i}.html"} for i in range(4)]
    facade = FakeFacade(results=_ok_sequence(items, second_page=False))

    rows = await _adapter(facade, quota=_quota(tmp_path, 2)).fetch(_target(max_pages=1))

    assert len(rows) == 2, "上限 2 条：只打开 2 个详情页，已抓到的照常返回"
    detail_opens = [a for a in facade.actions if a[0] == "new_tab" and "job_detail" in str(a[1])]
    detail_navs = [a for a in facade.actions if a[0] == "navigate" and "job_detail" in str(a[1])]
    assert len(detail_opens) + len(detail_navs) == 2, "到达上限后不得再打开任何详情页"
    assert sorted(facade.opened_tabs()) == sorted(a for kind, a in facade.actions if kind == "close_tab")


@pytest.mark.asyncio
async def test_fetch_raises_unavailable_when_the_daily_cap_is_already_exhausted(tmp_path) -> None:
    quota = _quota(tmp_path, 1)
    assert quota.take() is True  # 当天的额度已被上一次任务用完
    facade = FakeFacade(results=_ok_sequence([LIST_ITEM]))

    with pytest.raises(SourceUnavailable, match="当日采集上限") as caught:
        await _adapter(facade, quota=quota).fetch(_target())

    assert "1" in str(caught.value)
    assert not [a for a in facade.actions if a[0] == "new_tab"], "没有额度时不得打开任何页面"


@pytest.mark.asyncio
async def test_each_detail_page_costs_exactly_one_quota_unit(tmp_path) -> None:
    items = [{**LIST_ITEM, "url": f"/job_detail/j{i}.html"} for i in range(3)]
    facade = FakeFacade(results=_ok_sequence(items, second_page=False))
    quota = _quota(tmp_path, 10)

    await _adapter(facade, quota=quota).fetch(_target(max_pages=1))

    assert quota.used() == 3, "每打开一个详情页计 1 次；列表页不计"
    assert json.loads((tmp_path / "quota.json").read_text(encoding="utf-8"))["used"] == 3


class FakeDriver:
    """只记录 Cookie 注入的假驱动（真驱动要连 Chrome，单测不碰）。"""

    port = 9222

    def __init__(self, log: list[tuple[str, Any]] | None = None) -> None:
        self.cookies: list[dict] = []
        self.log = log if log is not None else []
        self.closed = 0

    def set_cookies(self, cookies: list[dict]) -> int:
        self.cookies.extend(cookies)
        self.log.append(("inject_cookies", len(cookies)))
        return len(cookies)

    def close(self) -> None:
        self.closed += 1


def _cookie_file(tmp_path, cookies: list[dict]) -> str:
    path = tmp_path / "boss_cookies.json"
    path.write_text(json.dumps({"cookies": cookies}, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _settings_with_cookie_file(path: str):
    from types import SimpleNamespace

    return SimpleNamespace(
        collect_browser_cookie_file=path,
        # 冷却锁跟着 cookie 文件放在同一目录，测试之间互不污染（否则一次真风控会连累后面所有用例）。
        collect_browser_risk_lock_file=str(Path(path).with_name("boss_risk_lock.json")),
    )


def test_login_state_is_injected_from_the_cookie_file(tmp_path, monkeypatch) -> None:
    """BOSS 登录 Cookie 是会话 Cookie：浏览器重启就丢，所以每次任务都要注入一次。"""
    path = _cookie_file(
        tmp_path,
        [
            {"name": "bst", "value": "session", "domain": ".zhipin.com", "path": "/"},
            {"name": "wt2", "value": "session", "domain": "www.zhipin.com", "path": "/"},
            {"name": "other", "value": "x", "domain": ".example.com", "path": "/"},
        ],
    )
    monkeypatch.setattr(boss_browser, "get_settings", lambda: _settings_with_cookie_file(path))
    driver = FakeDriver()
    adapter = BossBrowserAdapter(facade=FakeFacade(), chrome=FakeChrome(), driver=driver)

    assert adapter._inject_login_state() == 2, "只搬 BOSS 自己的 Cookie，别把别的站点登录态一起写进去"
    assert [c["name"] for c in driver.cookies] == ["bst", "wt2"]


def test_login_state_is_skipped_when_the_file_is_missing(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        boss_browser,
        "get_settings",
        lambda: _settings_with_cookie_file(str(tmp_path / "nope.json")),
    )
    driver = FakeDriver()
    adapter = BossBrowserAdapter(facade=FakeFacade(), chrome=FakeChrome(), driver=driver)

    assert adapter._inject_login_state() == 0
    assert driver.cookies == [], "没有文件就不注入，宿主已登录的场景照常能采集"


def test_a_broken_login_file_does_not_break_collection(tmp_path, monkeypatch) -> None:
    path = tmp_path / "boss_cookies.json"
    path.write_text("{这不是 JSON", encoding="utf-8")
    monkeypatch.setattr(boss_browser, "get_settings", lambda: _settings_with_cookie_file(str(path)))
    driver = FakeDriver()
    adapter = BossBrowserAdapter(facade=FakeFacade(), chrome=FakeChrome(), driver=driver)

    assert adapter._inject_login_state() == 0, "坏文件只跳过注入，不能把整次采集打断"


@pytest.mark.asyncio
async def test_collect_injects_login_state_before_opening_the_search_page(tmp_path, monkeypatch) -> None:
    path = _cookie_file(tmp_path, [{"name": "bst", "value": "s", "domain": ".zhipin.com", "path": "/"}])
    monkeypatch.setattr(boss_browser, "get_settings", lambda: _settings_with_cookie_file(path))
    facade = FakeFacade(results=_ok_sequence([LIST_ITEM], second_page=False))
    driver = FakeDriver(log=facade.actions)

    rows = await BossBrowserAdapter(
        facade=facade,
        chrome=FakeChrome(),
        driver=driver,
        sleep=facade.record_sleep,
        randint=lambda lo, hi: (lo + hi) / 2,
    ).fetch(_target(max_pages=1))

    assert len(rows) == 1
    kinds = [kind for kind, _v in facade.actions]
    assert "inject_cookies" in kinds
    assert kinds.index("inject_cookies") < kinds.index("new_tab"), "必须先把登录态灌进去，再打开页面"


def test_default_facade_is_wired_to_the_cdp_driver() -> None:
    """默认门面必须由自研 CDP 驱动填充，且滚动能力在位（滚动列表翻页要用）。"""
    adapter = BossBrowserAdapter(chrome=FakeChrome())
    driver = adapter.driver
    facade = adapter.facade

    assert isinstance(driver, CdpDriver)
    assert driver.chrome is adapter.chrome, "驱动必须复用适配器持有的浏览器实例"
    assert facade.new_tab == driver.new_tab
    assert facade.evaluate == driver.evaluate
    assert facade.scroll == driver.scroll
    assert facade.scroll is not None, "滚动列表翻页依赖 scroll"


@pytest.mark.asyncio
async def test_fetch_does_not_block_the_event_loop() -> None:
    # 浏览器门面是同步阻塞的：必须在别的线程里跑，否则整个后端在采集期间卡死
    facade = FakeFacade(results=_ok_sequence([LIST_ITEM]))
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    heartbeat = asyncio.create_task(ticker())
    try:
        adapter = BossBrowserAdapter(
            facade=facade, chrome=FakeChrome(), sleep=time.sleep, randint=lambda lo, hi: 0.2
        )
        await adapter.fetch(_target())
    finally:
        heartbeat.cancel()
    assert ticks >= 5, f"采集期间事件循环被卡住了（只跳了 {ticks} 次）"


# ── build_row 的其余字段合同 ────────────────────────────────────────────────


def test_build_row_truncates_title_and_joins_requirements() -> None:
    item = {**LIST_ITEM, "title": "前" * 300}
    row = build_row(item, {**DETAIL, "title": "前" * 300}, target=_target(), keyword="x", city_code="1")
    assert row is not None
    assert len(row.title) == 200
    assert row.requirements == "经验：3-5年；学历：本科"


def test_build_row_falls_back_to_search_city_when_location_is_empty() -> None:
    row = build_row({**LIST_ITEM, "location": ""}, DETAIL, target=_target(city="深圳"), keyword="x", city_code="1")
    assert row is not None and row.city == "深圳"


@pytest.mark.parametrize(
    ("patch", "expected"),
    [
        ({"tags": ["实习", "本科"]}, "实习"),
        ({"recruitment_type": "intern"}, "实习"),
        ({"recruitment_type": "campus"}, "全职"),
    ],
)
def test_build_row_employment_type_rules(patch: dict, expected: str) -> None:
    item = {**LIST_ITEM, **{k: v for k, v in patch.items() if k == "tags"}}
    detail = {**DETAIL, **{k: v for k, v in patch.items() if k != "tags"}}
    row = build_row(item, detail, target=_target(), keyword="x", city_code="1")
    assert row is not None and row.employment_type == expected


def test_build_row_accepts_absolute_zhipin_url_only() -> None:
    ok = build_row(
        {**LIST_ITEM, "url": "https://www.zhipin.com/job_detail/abs.html"},
        DETAIL,
        target=_target(),
        keyword="x",
        city_code="1",
    )
    assert ok is not None and ok.source_url == "https://www.zhipin.com/job_detail/abs.html"
    assert (
        build_row(
            {**LIST_ITEM, "url": "http://www.zhipin.com/job_detail/x.html"},
            DETAIL,
            target=_target(),
            keyword="x",
            city_code="1",
        )
        is None
    )


def test_build_row_never_puts_hr_text_into_description() -> None:
    row = build_row(LIST_ITEM, DETAIL, target=_target(), keyword="x", city_code="1")
    assert row is not None
    blob = json.dumps(row.raw_payload, ensure_ascii=False) + (row.description or "") + (row.requirements or "")
    assert "张三" not in blob and "招聘经理" not in blob


# ── S5.1：取消要真的停、浏览器要单飞 ─────────────────────────────────────────
#
# 每个用例都能证伪一种真实故障（S5 真机都发生过）：
# - 点了取消，采集线程照旧跑完并写库；
# - 点了取消，下一个步骤还能开出来；
# - 两个任务同时抢同一个浏览器，互相把页面导航走，后一个失败。


class CancelAfterEvaluate(FakeFacade):
    """在第 N 次 evaluate 时把任务标记成"已取消"，模拟用户中途点取消。"""

    def __init__(self, after: int, task_id: int, **kwargs: Any):
        super().__init__(**kwargs)
        self._after = after
        self._count = 0
        self._task_id = task_id

    def _evaluate(self, target: str, expression: str) -> Any:
        self._count += 1
        if self._count == self._after:
            request_cancel(self._task_id)
        return super()._evaluate(target, expression)


@pytest.mark.asyncio
async def test_cancel_before_start_never_opens_the_browser() -> None:
    task_id = 9101
    request_cancel(task_id)
    facade = FakeFacade(results=_ok_sequence([LIST_ITEM], second_page=False))
    chrome = FakeChrome()
    try:
        with pytest.raises(TaskCancelled):
            await _adapter(facade, chrome=chrome).fetch(_target(task_id=task_id))
    finally:
        clear_cancel(task_id)
    assert chrome.opens == 0, "已取消的任务不得再拉起浏览器"
    assert facade.actions == [], "已取消的任务不得再碰浏览器门面"


@pytest.mark.asyncio
async def test_cancel_midway_stops_before_the_next_detail_page() -> None:
    task_id = 9102
    items = [LIST_ITEM, {**LIST_ITEM, "url": "/job_detail/abc124.html"}]
    # 序列：风险检测 → 列表 → 详情1(风险、详情) → 详情2(风险、详情)
    facade = CancelAfterEvaluate(
        4,  # 第 4 次 evaluate 落在"详情页 2 的风险检测"之前
        task_id,
        results=_ok_sequence(items, second_page=False),
    )
    try:
        with pytest.raises(TaskCancelled):
            await _adapter(facade).fetch(_target(task_id=task_id, max_items=10, max_pages=1))
    finally:
        clear_cancel(task_id)

    navigations = [url for kind, url in ((a[0], a[1]) for a in facade.actions) if kind == "navigate"]
    detail_hits = [url for url in navigations if isinstance(url, tuple) and "abc124" in url[1]]
    assert not detail_hits, "取消之后不得再打开下一条详情页"


@pytest.mark.asyncio
async def test_second_task_is_rejected_while_another_holds_the_browser() -> None:
    holder, other = 9201, 9202
    acquire_browser(holder)
    facade = FakeFacade(results=_ok_sequence([LIST_ITEM], second_page=False))
    chrome = FakeChrome()
    try:
        with pytest.raises(SourceUnavailable, match="已有采集任务正在使用浏览器"):
            await _adapter(facade, chrome=chrome).fetch(_target(task_id=other))
    finally:
        release_browser(holder)

    assert chrome.opens == 0, "抢不到浏览器时不得启动第二个 Chrome"
    assert browser_owner() is None, "占用释放后必须回到空闲"

    # 释放之后同一个任务能正常进场（说明拒绝不是永久性的）
    rows = await _adapter(FakeFacade(results=_ok_sequence([LIST_ITEM], second_page=False))).fetch(
        _target(task_id=other, max_pages=1)
    )
    assert len(rows) == 1


# ── 人工救援：需要真人时弹宿主机窗口 + 处理完后接着采 + 保底 ────────────────────
#
# 真实故障：BOSS 弹验证码/账号异常时适配器只报错不弹窗，用户看不到可操作的窗口，任务就"卡死"了。
# 现在的分工：登录墙 / 验证码 / 账号异常 → 弹窗等人处理 → 处理完续上登录态回原页面继续采；
# 一个任务最多弹一次，桥没开/超时/处理完还报 → 立刻停下报清楚，不挂死也不反复撞风控。

_BLOCKED_URL = "https://www.zhipin.com/web/geek/jobs?query=%E5%89%8D%E7%AB%AF"


def _risk(kind: str) -> str:
    return json.dumps({"risk": kind, "evidence": kind})


@pytest.mark.asyncio
async def test_captcha_pops_host_window_then_continues_after_verified(monkeypatch, tmp_path) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(boss_browser, "request_host_login", lambda **kw: calls.append(kw) or {"ok": True})
    states = iter([("waiting", "验证窗口已弹出"), ("verified", "验证已通过，已导出 30 条 Cookie")])
    monkeypatch.setattr(boss_browser, "read_window_state", lambda: next(states, ("verified", "已通过")))
    seq = [
        _risk("captcha"),
        _risk("captcha"),
        _BLOCKED_URL,  # _is_login_page 取当前地址
        _BLOCKED_URL,  # _try_human_rescue 取当前地址带去给窗口
        json.dumps({"risk": None}),  # 处理完回到原页面复查：干净了
        json.dumps([LIST_ITEM]),  # 接着读列表
        json.dumps({"risk": None}),
        json.dumps(DETAIL),
    ]
    facade = FakeFacade(results=seq)

    rows = await _adapter(facade, quota=_quota(tmp_path, 10)).fetch(_target(max_pages=1))

    assert len(rows) == 1, "验证码处理完之后要接着把列表采完，而不是整个任务废掉"
    assert calls == [{"reason": "captcha", "url": _BLOCKED_URL}], "弹窗要说明是验证码，并带上出问题的页面"
    assert any(a[0] == "navigate" and a[1][1] == _BLOCKED_URL for a in facade.actions), "处理完要回到原页面"
    assert sorted(facade.opened_tabs()) == sorted(a for kind, a in facade.actions if kind == "close_tab")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "reason"),
    [("login_required", "login"), ("account_risk", "account_risk")],
)
async def test_other_human_risks_pop_the_window_with_their_own_reason(kind: str, reason: str, monkeypatch) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(
        boss_browser,
        "request_host_login",
        lambda **kw: calls.append(kw) or {"ok": False, "hint": "桥没开"},
    )
    facade = FakeFacade(results=[_risk(kind), _risk(kind), _BLOCKED_URL, _BLOCKED_URL])

    with pytest.raises(SourceBlocked) as caught:
        await _adapter(facade).fetch(_target())

    assert calls == [{"reason": reason, "url": _BLOCKED_URL}]
    assert "没能自动弹窗" in str(caught.value) and "桥没开" in str(caught.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["rate_limit", "blocked"])
async def test_non_human_risk_never_pops_the_window(kind: str, monkeypatch) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(boss_browser, "request_host_login", lambda **kw: calls.append(kw) or {"ok": True})
    facade = FakeFacade(results=[_risk(kind), _risk(kind), _BLOCKED_URL])

    with pytest.raises(SourceBlocked):
        await _adapter(facade).fetch(_target())

    assert calls == [], "访问频繁/被拦截不是真人点两下能解决的，弹窗只会让人白等"


@pytest.mark.asyncio
async def test_human_window_is_opened_at_most_once_per_task(monkeypatch, tmp_path) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(boss_browser, "request_host_login", lambda **kw: calls.append(kw) or {"ok": True})
    monkeypatch.setattr(boss_browser, "read_window_state", lambda: ("verified", "验证已通过"))
    seq = [
        _risk("captcha"),
        _risk("captcha"),  # 列表页撞验证码 → 弹窗
        _BLOCKED_URL,
        _BLOCKED_URL,
        json.dumps({"risk": None}),  # 处理完复查
        json.dumps([LIST_ITEM]),
        _risk("captcha"),
        _risk("captcha"),  # 刚过完又弹 → 不许再弹第二次
        "https://www.zhipin.com/web/geek/job_detail/abc123.html",
    ]
    facade = FakeFacade(results=seq)

    with pytest.raises(SourceBlocked, match="已经弹过一次") as caught:
        await _adapter(facade, quota=_quota(tmp_path, 10)).fetch(_target(max_pages=1))

    assert len(calls) == 1, "一个任务只弹一次窗，刚验证完又撞风控说明该停下来歇会儿"
    assert "已经弹过一次" in str(caught.value)


@pytest.mark.asyncio
async def test_waiting_too_long_gives_up_instead_of_hanging(tmp_path, monkeypatch) -> None:
    from app.config import get_settings

    monkeypatch.setattr(boss_browser, "request_host_login", lambda **kw: {"ok": True})
    monkeypatch.setattr(boss_browser, "read_window_state", lambda: ("waiting", "验证窗口已弹出"))
    monkeypatch.setattr(
        boss_browser,
        "get_settings",
        lambda: get_settings().model_copy(
            update={
                "collect_browser_risk_lock_file": str(tmp_path / "boss_risk_lock.json"),
                "collect_browser_human_wait_s": 10,
            }
        ),
    )
    facade = FakeFacade(results=[_risk("captcha"), _risk("captcha"), _BLOCKED_URL, _BLOCKED_URL])

    with pytest.raises(SourceBlocked, match="等了 10 秒") as caught:
        await _adapter(facade).fetch(_target())

    assert "还没检测到处理完成" in str(caught.value), "等超时要明说，别让用户以为还在等"
    assert facade.delays.count(2.0) >= 5, "轮询间隔 2 秒，10 秒预算最多问 5 次就该收手"


@pytest.mark.asyncio
async def test_window_error_is_reported_without_waiting_further(monkeypatch) -> None:
    monkeypatch.setattr(boss_browser, "request_host_login", lambda **kw: {"ok": True})
    monkeypatch.setattr(boss_browser, "read_window_state", lambda: ("error", "等待你完成验证超时，窗口已关闭"))
    facade = FakeFacade(results=[_risk("account_risk"), _risk("account_risk"), _BLOCKED_URL, _BLOCKED_URL])

    with pytest.raises(SourceBlocked, match="弹窗已结束但没处理成功") as caught:
        await _adapter(facade).fetch(_target())

    assert "等待你完成验证超时" in str(caught.value)


@pytest.mark.asyncio
async def test_rescue_reports_when_page_still_blocked_after_human_handled(monkeypatch, tmp_path) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(boss_browser, "request_host_login", lambda **kw: calls.append(kw) or {"ok": True})
    monkeypatch.setattr(boss_browser, "read_window_state", lambda: ("verified", "验证已通过"))
    seq = [
        _risk("captcha"),
        _risk("captcha"),
        _BLOCKED_URL,
        _BLOCKED_URL,
        _risk("captcha"),  # 回来复查：还在报
    ]
    facade = FakeFacade(results=seq, screenshot=lambda tab: None)

    with pytest.raises(SourceBlocked, match="仍在报") as caught:
        await _adapter(facade, quota=_quota(tmp_path, 10)).fetch(_target())

    assert len(calls) == 1
    assert "你已在弹窗里处理过" in str(caught.value)


@pytest.mark.asyncio
async def test_collect_stops_when_target_time_budget_is_used_up(monkeypatch, tmp_path) -> None:
    from app.config import get_settings

    monkeypatch.setattr(
        boss_browser,
        "get_settings",
        lambda: get_settings().model_copy(
            update={
                "collect_browser_risk_lock_file": str(tmp_path / "boss_risk_lock.json"),
                "collect_browser_target_time_budget_s": 600,
            }
        ),
    )
    ticks = iter([0.0] + [200.0 * i for i in range(1, 200)])
    monkeypatch.setattr(boss_browser.time, "monotonic", lambda: next(ticks, 9999.0))
    items = [{**LIST_ITEM, "url": f"/job_detail/t{i}.html"} for i in range(3)]
    facade = FakeFacade(results=_ok_sequence(items, second_page=False))
    adapter = _adapter(facade, quota=_quota(tmp_path, 10))

    rows = await adapter.fetch(_target(max_pages=1))

    assert len(rows) < 3, "时间预算到点要提前收手，不能为了几条岗位一直挂着"
    assert adapter.stop_reason and "时间预算" in adapter.stop_reason
    assert sorted(facade.opened_tabs()) == sorted(a for kind, a in facade.actions if kind == "close_tab")


@pytest.mark.asyncio
async def test_collect_stops_after_consecutive_detail_parse_misses(tmp_path) -> None:
    items = [{**LIST_ITEM, "url": f"/job_detail/m{i}.html"} for i in range(5)]
    seq: list[Any] = [json.dumps({"risk": None}), json.dumps(items)]
    for _ in items:
        seq += [json.dumps({"risk": None}), json.dumps({})]  # 详情页解析不出有效字段
    facade = FakeFacade(results=seq)
    adapter = _adapter(facade, quota=_quota(tmp_path, 10))

    rows = await adapter.fetch(_target(max_pages=1))

    assert rows == []
    assert adapter.stop_reason and "连续 3 条" in adapter.stop_reason, (
        "连续解析失败要停手，不能把 max_items 个详情全翻完"
    )
    detail_opens = [a for a in facade.actions if a[0] == "new_tab" and "job_detail" in str(a[1])]
    detail_navs = [a for a in facade.actions if a[0] == "navigate" and "job_detail" in str(a[1])]
    assert len(detail_opens) + len(detail_navs) == 3, "失败到阈值就停，后面的详情页不再打开"
