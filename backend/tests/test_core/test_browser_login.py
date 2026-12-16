"""登录态（Cookie 文件 + 登录窗口标记）与「叫宿主机弹窗」的接口测试。"""

from __future__ import annotations

import json

import pytest
from app.core.job_agent.collect.browser import login


def _write_cookie_file(path, names: list[str], exported_at: str = "2026-12-15 10:00:00") -> None:
    payload = {
        "exported_at": exported_at,
        "cookies": [{"name": name, "value": "x", "domain": ".zhipin.com"} for name in names],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_login_state_without_cookie_file(tmp_path, monkeypatch):
    monkeypatch.setattr(login, "cookie_file", lambda: tmp_path / "none.json")
    state = login.read_login_state(probe_bridge=False)
    assert state.logged_in is False
    assert state.cookie_count == 0
    assert "登录 BOSS" in state.hint()


def test_login_state_detects_login_cookie(tmp_path, monkeypatch):
    path = tmp_path / "cookies.json"
    _write_cookie_file(path, ["wt2", "bst", "zp_token"])
    monkeypatch.setattr(login, "cookie_file", lambda: path)
    state = login.read_login_state(probe_bridge=False)
    assert state.logged_in is True
    assert state.cookie_count == 3
    assert state.updated_at == "2026-12-15 10:00:00"


def test_login_state_does_not_treat_device_cookies_as_login(tmp_path, monkeypatch):
    """`wt2`/`bst` 未登录也有，只凭它们判断会误报"已登录"（踩过的坑）。"""
    path = tmp_path / "cookies.json"
    _write_cookie_file(path, ["wt2", "bst"])
    monkeypatch.setattr(login, "cookie_file", lambda: path)
    assert login.read_login_state(probe_bridge=False).logged_in is False


def test_login_state_reports_waiting_window(tmp_path, monkeypatch):
    path = tmp_path / "cookies.json"
    monkeypatch.setattr(login, "cookie_file", lambda: path)
    marker = tmp_path / "boss_login_state.json"
    marker.write_text(
        json.dumps({"state": "waiting", "message": "窗口已弹出", "started_ts": 0}),
        encoding="utf-8",
    )
    state = login.read_login_state(probe_bridge=False)
    assert state.window == "expired"  # started_ts=0 → 早就超时，别一直显示"正在登录"
    assert "重新点" in state.window_message


def test_request_host_login_when_bridge_down(monkeypatch):
    monkeypatch.setattr(login, "bridge_url", lambda: "http://127.0.0.1:1")
    result = login.request_host_login(timeout=0.5)
    assert result["ok"] is False
    assert "login_bridge" in result["hint"]


# ── 弹窗地址白名单 / 窗口状态 / 文案 ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.zhipin.com/web/geek/jobs?query=x", "https://www.zhipin.com/web/geek/jobs?query=x"),
        ("  https://zhipin.com/  ", "https://zhipin.com/"),
        ("http://www.zhipin.com/web/geek/jobs", None),  # 只认 https
        ("https://evil.example.com/", None),  # 外部域名
        ("https://www.zhipin.com.evil.com/", None),  # 前缀伪装
        ("javascript:alert(1)", None),
        ("", None),
        (None, None),
        (123, None),
    ],
)
def test_safe_boss_url_only_allows_official_https(url, expected):
    """登录桥开在宿主机上，窗口脚本会直接打开传入地址：不是 BOSS 官方 https 就拒绝。"""
    assert login.safe_boss_url(url) == expected


def test_read_window_state_reads_the_marker_file(tmp_path, monkeypatch):
    path = tmp_path / "cookies.json"
    monkeypatch.setattr(login, "cookie_file", lambda: path)
    assert login.read_window_state() == ("none", ""), "没有标记文件时是 none"
    (tmp_path / "boss_login_state.json").write_text(
        json.dumps({"state": "verified", "message": "验证已通过，已导出 30 条 Cookie"}, ensure_ascii=False),
        encoding="utf-8",
    )
    assert login.read_window_state() == ("verified", "验证已通过，已导出 30 条 Cookie")


def test_verified_window_hint_is_not_shown_as_still_waiting():
    state = login.LoginState(window="verified", logged_in=True)
    assert "验证已通过" in state.hint()
