"""采集风控判定（S4.2）：把"页面上的信号"翻译成"一个明确的停止原因"。

判定顺序（结构证据优先，文字证据兜底）：
    1. 验证码元素 / 验证码地址 → captcha
    2. 错误路径或错误状态码 → blocked
    3. 页面**没有正常内容**时，才看文字（"访问被拒绝""操作频繁"）→ blocked / rate_limit

为什么要"没有正常内容"这个前置条件：
    登录页上有"验证码登录"四个字，正常搜索页也可能出现"403"之类的筛选词。
    不看结构直接匹配文字，会把"正常页面"判成"被封"，导致明明能采却停了。
"""

from __future__ import annotations

import json
import re
from typing import Any

#: 未登录时 BOSS 把搜索页跳到 `/web/user/`（不是带 login 参数的地址）。
LOGIN_PAGE_PATTERN = re.compile(r"^https?://(?:www\.)?zhipin\.com/web/user/?(?:[?#].*)?$")

#: 风控类型 → 给人看的中文原因（管理端与日志共用一套话术）。
RISK_REASONS: dict[str, str] = {
    "captcha": "BOSS 出现验证码",
    "login_required": (
        "BOSS 登录状态已失效，请在采集专用 Chrome 中重新登录"
        "（在 backend 目录运行 python scripts/collect_browser_dryrun.py --login）"
    ),
    "rate_limit": "BOSS 提示访问频繁",
    "blocked": "BOSS 拦截了请求（不代表账号被封）",
}

VALID_KINDS = {"captcha", "login_required", "rate_limit", "blocked"}


def normalize_risk(raw: Any) -> dict[str, str] | None:
    """把脚本的返回值（对象或 JSON 字符串）收敛成 `{kind, evidence}`；无风险返回 None。"""
    value = raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(value, dict):
        return None
    kind = str(value.get("risk") or "").strip()
    if not kind:
        return None
    return {"kind": kind, "evidence": str(value.get("evidence") or "unspecified")}


def is_login_page(url: Any) -> bool:
    """当前地址是否是"未登录被跳转"的登录页（而不是验证码页）。"""
    return bool(LOGIN_PAGE_PATTERN.match(str(url or "").strip()))


def describe(kind: str) -> str:
    """风控类型的中文原因；未知类型给一句兜底话术。"""
    return RISK_REASONS.get(kind, "BOSS 检测到风险")


def describe_signal(signal: dict[str, str], *, login_page: bool = False) -> str:
    """把一次确认过的风控信号变成一个可以直接抛给用户的句子。

    验证码 + 登录页这个组合，对使用者要说成"需要重新登录"——
    否则他看到的会是"出现验证码"，而实际要做的是去登录。
    """
    kind = signal.get("kind") or ""
    evidence = signal.get("evidence") or "unspecified"
    if kind == "captcha" and login_page:
        return f"{RISK_REASONS['login_required']}（login_page）"
    return f"{describe(kind)}，本轮采集已停止（{evidence}）"


__all__ = [
    "LOGIN_PAGE_PATTERN",
    "RISK_REASONS",
    "VALID_KINDS",
    "describe",
    "describe_signal",
    "is_login_page",
    "normalize_risk",
]
