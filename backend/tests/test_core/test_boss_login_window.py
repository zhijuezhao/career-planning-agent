"""登录窗口脚本里"挑标签页"这件小事（踩过一次 KeyError）。

真机现象：点「登录 BOSS」窗口弹出来又立刻关掉，日志只留一句"登录窗口已关闭"，
cookie 一条没变——因为 `Target.getTargets` 返回的键是 `targetId`，脚本却按 `id` 取。
"""

from __future__ import annotations

from scripts.boss_login_window import LOGIN_URL, page_target_id, resolve_target_url


def test_picks_the_first_page_by_target_id() -> None:
    targets = [
        {"type": "service_worker", "targetId": "sw-1"},
        {"type": "page", "targetId": "page-1"},
        {"type": "page", "targetId": "page-2"},
    ]
    assert page_target_id(targets) == "page-1", "CDP 的键是 targetId，别再写成 id"


def test_accepts_the_short_id_key_too() -> None:
    """`/json/list` 风格（键叫 id）也要能吃，省得两种来源各写一套。"""
    assert page_target_id([{"type": "page", "id": "abc"}]) == "abc"


def test_returns_none_when_there_is_no_page() -> None:
    assert page_target_id([]) is None
    assert page_target_id([{"type": "service_worker", "targetId": "sw"}]) is None
    assert page_target_id([{"type": "page"}]) is None
    assert page_target_id([{"type": "page", "targetId": ""}]) is None


def test_ignores_junk_entries() -> None:
    assert page_target_id([None, "page-1", {"type": "page", "targetId": "ok"}]) == "ok"  # type: ignore[list-item]


# ── 弹窗直接打开"出问题的页面"（验证码 / 账号异常）────────────────────────────


def test_resolve_target_url_keeps_a_valid_boss_url() -> None:
    url = "https://www.zhipin.com/web/geek/jobs?query=x"
    assert resolve_target_url(url) == url


def test_resolve_target_url_falls_back_to_login_page_on_anything_else() -> None:
    assert resolve_target_url("") == LOGIN_URL
    assert resolve_target_url(None) == LOGIN_URL
    assert resolve_target_url("https://evil.example.com/") == LOGIN_URL, "窗口只能打开 BOSS 官方地址"
    assert resolve_target_url("http://www.zhipin.com/") == LOGIN_URL
