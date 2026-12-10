"""拆件后的四个模块（字体解码 / 风控 / 城市编码 / 取证脚本）与驱动层。

这些用例守的是"拆件之后没有把原有能力弄丢"：
- 字体反混淆翻不出来时必须**明确标记**，不能把 PUA 字符当 0 元解析；
- 登录页不能被说成"验证码"（使用者会去等一个不存在的验证码）；
- 城市编码未收录时返回 None（宁可不采，不静默采错城市）；
- 取证脚本里**不能出现任何 HR 字段**（数据边界前移）；
- 驱动失败时把异常转成"None/False + 一句原因"，不能一路炸到适配器外面。
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from app.core.job_agent.collect.adapters.boss_browser import build_row
from app.core.job_agent.collect.browser import cities
from app.core.job_agent.collect.browser import driver as driver_module
from app.core.job_agent.collect.browser.cdp import CdpEndpoint, CdpError, CdpEvaluationError
from app.core.job_agent.collect.browser.driver import CdpDriver
from app.core.job_agent.collect.browser.font_decode import (
    collect_font_urls,
    decode_text,
    digit_map,
    glyphs_of,
    has_private_glyphs,
    install_digit_map,
)
from app.core.job_agent.collect.browser.risk import describe_signal, is_login_page, normalize_risk
from app.core.job_agent.collect.browser.scripts import (
    JS_DETECT_RISK,
    JS_EXTRACT_DETAIL,
    JS_EXTRACT_LIST,
    job_id_from_url,
    public_job_url,
    search_url,
)
from app.core.job_agent.collect.types import CollectTarget, SourceUnavailable


# ── 字体反混淆 ──────────────────────────────────────────────────────────────
def test_decode_translates_private_glyphs_to_digits() -> None:
    # 真机日志里的原始形态：15-25K 被渲染成 \ue032\ue036-\ue033\ue036K
    raw = "\ue032\ue036-\ue033\ue036K"
    assert decode_text(raw) == "15-25K"


def test_decode_leaves_normal_text_alone_and_strips() -> None:
    assert decode_text("  6-11K ") == "6-11K"
    assert decode_text(None) == ""
    assert decode_text("面议") == "面议"


def test_has_private_glyphs_flags_only_untranslated_symbols() -> None:
    assert has_private_glyphs("\ue032K") is True
    assert has_private_glyphs("15-25K") is False
    assert has_private_glyphs("") is False


def test_install_digit_map_overrides_then_resets() -> None:
    default_table = digit_map()
    try:
        install_digit_map({"\ue100": "7"})
        assert decode_text("\ue100") == "7", "字体换版后新对照表必须生效"
    finally:
        install_digit_map(None)
    assert digit_map() == default_table, "传 None 必须退回默认表"


def test_install_digit_map_ignores_bad_entries() -> None:
    try:
        install_digit_map({"ab": "7", "\ue100": "77", "\ue101": "x"})
        assert decode_text("\ue100") == "\ue100", "非单字符/非单个数字的条目必须被忽略"
    finally:
        install_digit_map(None)


def test_collect_font_urls_dedupes_and_normalizes() -> None:
    css = """
    @font-face { src: url('//s3.zbjimg.com/a.woff2') format('woff2'); }
    @font-face { src: url("/static/b.woff") format('woff'); }
    @font-face { src: url('//s3.zbjimg.com/a.woff2') format('woff2'); }
    """
    assert collect_font_urls(css) == ["https://s3.zbjimg.com/a.woff2", "https://www.zhipin.com/static/b.woff"]


def test_glyphs_of_only_returns_private_area_chars() -> None:
    assert glyphs_of(["\ue032K", "普通文本", "\ue036-\ue033"]) == {"\ue032", "\ue036", "\ue033"}


# ── 风控判定 ────────────────────────────────────────────────────────────────
def test_normalize_risk_accepts_objects_and_json_strings() -> None:
    assert normalize_risk({"risk": "captcha", "evidence": "unit"}) == {"kind": "captcha", "evidence": "unit"}
    assert normalize_risk(json.dumps({"risk": "blocked"})) == {"kind": "blocked", "evidence": "unspecified"}
    assert normalize_risk({"risk": None}) is None
    assert normalize_risk("not-json") is None
    assert normalize_risk(None) is None


def test_login_page_detection_matches_only_the_redirect_page() -> None:
    assert is_login_page("https://www.zhipin.com/web/user/") is True
    assert is_login_page("https://www.zhipin.com/web/user/?ka=header-login") is True
    assert is_login_page("https://www.zhipin.com/web/user#login") is True
    # 正常搜索页/详情页/带 login 参数的地址都不能判成登录页
    assert is_login_page("https://www.zhipin.com/web/geek/job?query=%E5%89%8D%E7%AB%AF") is False
    assert is_login_page("https://www.zhipin.com/job_detail/abc123.html") is False
    assert is_login_page("") is False


def test_captcha_on_login_page_is_reported_as_expired_login() -> None:
    text = describe_signal({"kind": "captcha", "evidence": "captcha_page"}, login_page=True)
    assert "重新登录" in text
    assert "验证码" not in text, "登录页不能报成验证码，否则使用者会去等一个不存在的验证码"


def test_other_signals_keep_their_own_wording() -> None:
    assert "验证码" in describe_signal({"kind": "captcha", "evidence": "captcha_element"})
    assert "拦截" in describe_signal({"kind": "blocked", "evidence": "blocked_title"})
    assert "频繁" in describe_signal({"kind": "rate_limit", "evidence": "rate_limit_page"})
    assert "风险" in describe_signal({"kind": "unknown_kind"})
    # 证据要带出来，方便回查是哪条判定触发的
    assert "captcha_element" in describe_signal({"kind": "captcha", "evidence": "captcha_element"})


# ── 城市编码 ────────────────────────────────────────────────────────────────
def test_city_code_normalizes_suffix_and_common_cities() -> None:
    assert cities.city_code("广州市") == "101280100"
    assert cities.city_code("广州") == "101280100"
    assert cities.city_code(" 张家口市 ") == "101090300"
    assert cities.city_code("全国") == cities.NATIONWIDE_CITY_CODE
    assert cities.city_code("") == cities.NATIONWIDE_CITY_CODE
    assert cities.city_code(None) == cities.NATIONWIDE_CITY_CODE


def test_unknown_city_returns_none_instead_of_a_guess() -> None:
    # 猜一个编号比报错更危险：会静默采到别的城市的岗位。
    assert cities.city_code("不存在的城市") is None


def test_known_cities_excludes_nationwide() -> None:
    assert "全国" not in cities.known_cities()
    assert "广州" in cities.known_cities()


# ── 取证脚本 ────────────────────────────────────────────────────────────────
def test_search_url_encodes_keyword_and_only_adds_page_after_first() -> None:
    assert "query=%E5%89%8D%E7%AB%AF" in search_url("前端", "101280100")
    assert "&page=2" not in search_url("前端", "101280100", page=1)
    assert "&page=2" in search_url("前端", "101280100", page=2)


def test_job_id_from_url_handles_detail_paths() -> None:
    assert job_id_from_url("https://www.zhipin.com/job_detail/abc123.html?lid=x") == "abc123"
    assert job_id_from_url("https://www.zhipin.com/job_detail/abc123.html") == "abc123"
    assert job_id_from_url("https://www.zhipin.com/job_detail/abc123") == "abc123"
    assert job_id_from_url("") == ""


def test_public_job_url_strips_session_params_and_keeps_only_the_detail_path() -> None:
    """展示给用户的链接必须是"不带 token/安全参数"的公开地址：会话过期也能打开。"""
    assert (
        public_job_url("https://www.zhipin.com/job_detail/abc123.html?lid=3&securityId=XYZ&sessionId=1")
        == "https://www.zhipin.com/job_detail/abc123.html"
    )
    assert public_job_url("/job_detail/abc123.html?lid=1#top") == "https://www.zhipin.com/job_detail/abc123.html"
    assert public_job_url("job_detail/abc123.html") == "https://www.zhipin.com/job_detail/abc123.html"
    assert public_job_url("https://www.zhipin.com/job_detail/abc123") == "https://www.zhipin.com/job_detail/abc123.html"
    # 非详情页 / 空值 / 再往下钻子路径：都不是可展示的岗位链接
    assert public_job_url("https://www.zhipin.com/web/geek/job?query=前端") is None
    assert public_job_url("") is None
    assert public_job_url("https://www.zhipin.com/job_detail/abc123.html/sub") is None


def test_build_row_uses_the_public_link_and_records_the_boss_id() -> None:
    target = CollectTarget(task_id=1, industry_code="internet", title="前端开发", city="广州")
    item = {
        "title": "前端开发工程师",
        "salary": "\\ue032\\ue036-\\ue033\\ue036K",
        "experience": "3-5年",
        "education": "本科",
        "tags": ["3-5年", "本科"],
        "company": "示例科技",
        "location": "广州·天河区",
        "url": "/job_detail/abc123.html?lid=7&securityId=TokenOnlyForThisSession",
    }
    detail = {
        "title": "前端开发工程师",
        "salary": "15-25K",
        "experience": "3-5年",
        "education": "本科",
        "jd": "负责 Web 前端开发，熟悉 React。" * 3,
        "company": "示例科技",
        "company_size": "100-499人",
        "company_industry": "互联网",
        "recruitment_type": "experienced",
        "url": "/job_detail/abc123.html",
    }

    row = build_row(item, detail, target=target, keyword="前端开发", city_code="101280100")

    assert row is not None
    assert row.source_url == "https://www.zhipin.com/job_detail/abc123.html"
    assert "securityId" not in row.source_url and "lid=" not in row.source_url
    assert row.raw_payload["boss_id"] == "abc123"
    assert row.salary == "15-25K" and (row.salary_min_monthly, row.salary_max_monthly) == (15000, 25000)


def test_detail_script_never_extracts_hr_fields() -> None:
    """数据边界前移到取证层：脚本里不能出现 HR 个人信息的字段名。"""
    for forbidden in ("hr_name", "hr_title", "hr_active", "boss-active-time", "job-boss-info"):
        assert forbidden not in JS_EXTRACT_DETAIL, f"取证脚本不得读取 {forbidden}"


def test_scripts_are_self_contained_expressions() -> None:
    for name, script in (
        ("list", JS_EXTRACT_LIST),
        ("detail", JS_EXTRACT_DETAIL),
        ("risk", JS_DETECT_RISK),
    ):
        assert script.strip().startswith("(() =>"), f"{name} 脚本必须是可求值的 IIFE"
        assert script.strip().endswith(")()"), f"{name} 脚本必须自调用"
        assert script.count("(() =>") == 1, f"{name} 脚本里不要再套一层 IIFE"
    # 三个脚本的前缀必须能互相区分（测试用前 24 字符定位调用）
    assert len({JS_EXTRACT_LIST[:24], JS_EXTRACT_DETAIL[:24], JS_DETECT_RISK[:24]}) == 3


def test_list_script_requires_a_link_and_detail_script_keeps_key_fields() -> None:
    assert "getAttribute('href')" in JS_EXTRACT_LIST
    assert "if (!nameEl || !href) return;" in JS_EXTRACT_LIST, "没有标题或没有 href 的卡片必须直接跳过"
    for field in (".info-primary", ".job-sec-text", ".sider-company", "recruitment_type"):
        assert field in JS_EXTRACT_DETAIL


# ── 驱动层 ──────────────────────────────────────────────────────────────────
class FakeChrome:
    def __init__(self, port: int = 9222) -> None:
        self.port = port
        self.opens = 0
        self.closes = 0

    def open(self) -> bool:
        self.opens += 1
        return True

    def close(self) -> None:
        self.closes += 1

    def is_ready(self) -> bool:
        return True


class FakeWs:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.frames: list[str] = []
        self.closed = False

    def send(self, raw: str) -> None:
        request = json.loads(raw)
        self.sent.append(request)
        method = request["method"]
        if method == "Target.attachToTarget":
            result: dict[str, Any] = {"sessionId": "S1"}
        elif method == "Runtime.evaluate":
            expression = str((request.get("params") or {}).get("expression") or "")
            if "scrollTo" in expression or "scrollBy" in expression:
                result = {"result": {"type": "boolean", "value": True}}
            else:
                result = {"result": {"type": "string", "value": "complete"}}
        elif method == "Target.createTarget":
            result = {"targetId": "T1"}
        elif method == "Target.closeTarget":
            result = {}
        else:
            result = {}
        self.frames.append(json.dumps({"id": request["id"], "result": result}))

    def recv(self, timeout: float | None = None) -> str:
        return self.frames.pop(0)

    def close(self) -> None:
        self.closed = True


def test_driver_reports_not_ready_when_no_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(driver_module, "discover_endpoint", lambda *a, **kw: None)
    driver = CdpDriver(FakeChrome())
    assert driver.ready() is False
    assert driver.endpoint is None


def test_driver_ready_connects_once_and_delegates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        driver_module,
        "discover_endpoint",
        lambda *a, **kw: CdpEndpoint("http://127.0.0.1:9222", "ws://127.0.0.1:9222/devtools/browser/x", "Chrome/158"),
    )
    ws = FakeWs()
    connects: list[str] = []

    def connect(url: str, **kwargs: Any) -> FakeWs:
        connects.append(url)
        return ws

    driver = CdpDriver(FakeChrome(), connect=connect)
    assert driver.ready() is True
    assert driver.ready() is True
    assert len(connects) == 1, "ready 必须幂等，不能每次调用都新建连接"

    assert driver.new_tab("about:blank") == "T1"
    assert driver.evaluate("T1", "document.readyState") == "complete"
    assert driver.close_tab("T1") is True
    assert driver.scroll("T1", direction="bottom") is True

    driver.close()
    assert ws.closed is True
    assert driver.endpoint is None


def test_driver_requires_ready_before_operations() -> None:
    driver = CdpDriver(FakeChrome())
    with pytest.raises(SourceUnavailable):
        driver.new_tab("about:blank")
    # 未就绪时"关页/滚动"这种清理类动作只能返回 False，不能抛异常打断清理
    assert driver.close_tab("T1") is False
    assert driver.scroll("T1", direction="bottom") is False


def test_driver_swallows_page_errors_and_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        driver_module,
        "discover_endpoint",
        lambda *a, **kw: CdpEndpoint("http://127.0.0.1:9222", "ws://127.0.0.1:9222/devtools/browser/x", "Chrome"),
    )

    class ErrorWs(FakeWs):
        def send(self, raw: str) -> None:
            request = json.loads(raw)
            self.sent.append(request)
            self.frames.append(
                json.dumps(
                    {
                        "id": request["id"],
                        "result": {
                            "result": {"type": "object"},
                            "exceptionDetails": {"text": "Uncaught", "exception": {"description": "TypeError: boom"}},
                        },
                    }
                )
            )

    driver = CdpDriver(FakeChrome(), connect=lambda *a, **kw: ErrorWs())
    assert driver.ready() is True
    assert driver.evaluate("T1", "null.x") is None
    # 页面脚本出错是"这一页读不出来"，不应该让整轮采集中断——适配器会把它归为"无法解析"。


def test_driver_uses_the_chrome_port(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def fake_discover(url: str, **kwargs: Any) -> None:
        seen.append(url)
        return None

    monkeypatch.setattr(driver_module, "discover_endpoint", fake_discover)
    driver = CdpDriver(FakeChrome(port=9333))
    driver.ready()
    assert seen == ["127.0.0.1:9333"]


def test_driver_swallows_cdp_error_on_navigate_and_returns_false(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        driver_module,
        "discover_endpoint",
        lambda *a, **kw: CdpEndpoint("http://127.0.0.1:9222", "ws://127.0.0.1:9222/devtools/browser/x", "Chrome"),
    )

    class NavErrorWs(FakeWs):
        def send(self, raw: str) -> None:
            request = json.loads(raw)
            self.sent.append(request)
            if request["method"] == "Page.navigate":
                self.frames.append(json.dumps({"id": request["id"], "error": {"code": -32000, "message": "net::ERR"}}))
                return
            super().send(raw)

    driver = CdpDriver(FakeChrome(), connect=lambda *a, **kw: NavErrorWs())
    assert driver.ready() is True
    assert driver.navigate("T1", "https://www.zhipin.com/") is False


def test_map_of_error_types_is_distinguishable() -> None:
    # 上层要能区分"页面代码错"和"命令被拒"：两者都是 CdpError，但子类不同。
    assert issubclass(CdpEvaluationError, CdpError)
