"""宿主机登录桥：`POST /login` 的请求体 → 窗口脚本参数。

真机故障：采集中撞验证码/账号异常时，适配器早就把 `reason`/`url` 发出去了，桥却只看
`args` 列表，把它们全丢了，弹出来的窗口还是普通登录页——用户看不到出问题的那个页面。
"""

from __future__ import annotations

from scripts import login_bridge

_BOSS_URL = "https://www.zhipin.com/web/geek/jobs?query=x"


def test_window_args_carry_reason_and_safe_url() -> None:
    assert login_bridge._window_args({"reason": "captcha", "url": _BOSS_URL}) == [
        "--reason",
        "captcha",
        "--url",
        _BOSS_URL,
    ]


def test_window_args_drop_unknown_reason_and_non_boss_url() -> None:
    evil = {"reason": "please-open-evil", "url": "https://evil.example.com/"}
    assert login_bridge._window_args(evil) == ["--reason", "login"], "不认识的 reason 回落成 login，外部地址直接丢掉"
    http_url = {"reason": "account_risk", "url": "http://www.zhipin.com/web/geek/job"}
    assert login_bridge._window_args(http_url) == ["--reason", "account_risk"], "非 https 的地址也不给窗口"


def test_window_args_keep_working_for_legacy_callers() -> None:
    assert login_bridge._window_args({}) == ["--reason", "login"]
    assert login_bridge._window_args({"args": ["--timeout", "120"]}) == ["--timeout", "120"]


def test_parse_body_tolerates_garbage() -> None:
    assert login_bridge._parse_body(b"") == {}
    assert login_bridge._parse_body(b"not json") == {}
    assert login_bridge._parse_body(b"[1, 2]") == {}
    assert login_bridge._parse_body(b'{"reason": "captcha"}') == {"reason": "captcha"}
