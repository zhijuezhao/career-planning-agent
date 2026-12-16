"""采集风控判定（S4.2）：把"页面上的信号"翻译成"一个明确的停止原因"。

判定顺序（结构证据优先，文字证据兜底）：
    1. 登录墙：被跳到 `/web/user/` 或页面盖了登录弹层 → login_required
    2. 验证码元素 / 验证码地址 → captcha
    3. 账号异常 / 错误路径或错误状态码 → account_risk / blocked
    4. 页面**没有正常内容**时，才看文字（"访问被拒绝""操作频繁"）→ blocked / rate_limit

为什么要"没有正常内容"这个前置条件：
    登录页上有"验证码登录"四个字，正常搜索页也可能出现"403"之类的筛选词。
    不看结构直接匹配文字，会把"正常页面"判成"被封"，导致明明能采却停了。

哪些需要"真人操作"（弹窗给人处理）见 `HUMAN_ACTION_KINDS`：
    登录墙、验证码/安全验证、账号异常 —— 这几种人出手才有用；
    访问频繁 / 被拦截只能退避冷却，弹窗给人也没事可做。
"""

from __future__ import annotations

import json
import re
from typing import Any

#: 未登录时 BOSS 把搜索页跳到 `/web/user/`（不是带 login 参数的地址）。
LOGIN_PAGE_PATTERN = re.compile(r"^https?://(?:www\.)?zhipin\.com/web/user/?(?:[?#].*)?$")

#: 风控类型 → 给人看的中文原因（管理端与日志共用一套话术）。
RISK_REASONS: dict[str, str] = {
    "captcha": "BOSS 出现验证码/安全验证，需要你手动通过",
    "login_required": (
        "BOSS 登录状态已失效，需要重新登录：管理端点「登录 BOSS」会弹出一个登录窗口"
        "（宿主机登录桥在跑的话，采集撞上登录墙时也会自动弹）"
    ),
    "account_risk": "BOSS 提示账号异常/受限，需要你在弹窗里看一眼账号状态",
    "rate_limit": "BOSS 提示访问频繁",
    "blocked": "BOSS 拦截了请求（不代表账号被封）",
}

VALID_KINDS = {"captcha", "login_required", "account_risk", "rate_limit", "blocked"}

#: 需要"真人操作"才能继续的拦截类型：登录墙、验证码/安全验证、账号异常。
#: 这几种弹窗让真人处理才有意义；rate_limit / blocked 只能退避冷却，弹窗也没事可做。
HUMAN_ACTION_KINDS = frozenset({"login_required", "captcha", "account_risk"})

#: 风控类型 → 宿主机弹窗的 reason 参数（告诉窗口脚本"该让人做什么"）。
_HUMAN_REASONS: dict[str, str] = {
    "login_required": "login",
    "captcha": "captcha",
    "account_risk": "account_risk",
}


def needs_human(kind: str) -> bool:
    """这个风控类型是否应该弹窗请真人处理（而不是直接停下做冷却退避）。"""
    return kind in HUMAN_ACTION_KINDS


def human_reason(kind: str) -> str | None:
    """风控类型 → 弹窗 reason（login / captcha / account_risk）；不需要真人返回 None。"""
    return _HUMAN_REASONS.get(kind)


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
    "HUMAN_ACTION_KINDS",
    "LOGIN_PAGE_PATTERN",
    "RISK_REASONS",
    "VALID_KINDS",
    "describe",
    "describe_signal",
    "human_reason",
    "is_login_page",
    "needs_human",
    "normalize_risk",
]
