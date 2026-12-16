"""采集登录态：文件里有什么、什么时候导出的、要不要叫人来补一次登录。

分工（必须记清，否则会误判"已登录"）：
- **浏览器**：容器里的采集 Chrome（headless，profile 在 docker volume）。
- **登录**：在**宿主机**弹一个真窗口（`scripts/boss_login_window.py`），人自己扫码/密码登录；
  登录成功后把 zhipin.com 的 Cookie 导出成 JSON 文件（`COLLECT_BROWSER_COOKIE_FILE`）。
- **桥梁**：容器每次采集前把这个文件注入浏览器（`BossBrowserAdapter._inject_login_state`），
  因为 BOSS 的登录 Cookie 是会话 Cookie，浏览器一退就没了。

为什么不在容器里弹窗：容器里的 Chrome 跑在 Xvfb 虚拟屏上，桌面看不到窗口；
而且容器访问宿主机 loopback 会被 Chrome 的 Host 校验挡掉（403）。所以"弹窗"这件事只能在宿主机做。

两种触发方式：
1. 人在管理端点「登录 BOSS」→ 后端转发给宿主机登录桥（`scripts/login_bridge.py`）→ 弹窗；
2. 采集撞上**需要真人操作**的情况（登录墙 / 验证码 / 账号异常）→ 适配器自动调一次登录桥
   把窗口弹到你桌面，等你处理完，再把新的登录态注入采集浏览器回到原页面继续采
   （见 `BossBrowserAdapter._try_human_rescue`；等不到就以清楚的报错停下，不无限重试）。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from loguru import logger

from app.config import get_settings

#: BOSS 登录后一定会种上的 Cookie（任一条出现就算登录了）。
#: `wt2` / `bst` 是设备标识，未登录也有——拿它们判断会误报"登录成功"（踩过）。
LOGIN_COOKIE_HINTS = ("zp_token", "geek_zp_token")

#: 登录桥默认地址：容器里指向宿主机；直接跑在后端进程里时就是 127.0.0.1。
DEFAULT_BRIDGE_URL = "http://host.docker.internal:8766"


def cookie_file() -> Path:
    return Path(get_settings().collect_browser_cookie_file).expanduser()


def state_file() -> Path:
    """宿主机登录窗口写的状态标记（容器与宿主共享 backend 目录，所以两边都读得到）。"""
    path = cookie_file()
    return path.with_name("boss_login_state.json")


@dataclass
class LoginState:
    """给人看的一句话：现在到底能不能采、要不要去登录。"""

    cookie_count: int = 0
    updated_at: str | None = None
    logged_in: bool = False
    #: 登录窗口的状态：none / waiting / logged_in / error
    window: str = "none"
    window_message: str = ""
    window_since: str | None = None
    bridge: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "logged_in": self.logged_in,
            "cookie_count": self.cookie_count,
            "updated_at": self.updated_at,
            "window": self.window,
            "window_message": self.window_message,
            "window_since": self.window_since,
            "bridge": self.bridge,
            **self.extra,
        }

    def hint(self) -> str:
        if self.window == "waiting":
            return "登录窗口已弹出：在弹出的 Chrome 里完成登录/验证，这里会自动变成已处理"
        if self.window == "verified":
            return "验证已通过并导出了新的登录态，采集会自动接着跑"
        if self.logged_in:
            return "登录态文件有效，采集时会自动注入（BOSS 仍可能要求重新登录）"
        return "还没有可用的登录态：点「登录 BOSS」弹出登录窗口，登录完成后自动导出"


def _read_cookie_file() -> tuple[int, str | None, bool]:
    path = cookie_file()
    if not path.is_file():
        return 0, None, False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0, None, False
    cookies = data.get("cookies") if isinstance(data, dict) else data
    if not isinstance(cookies, list):
        return 0, None, False
    names = {str(item.get("name") or "") for item in cookies if isinstance(item, dict)}
    logged = any(hint in names for hint in LOGIN_COOKIE_HINTS)
    updated = data.get("exported_at") if isinstance(data, dict) else None
    if not updated:
        try:
            updated = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
        except OSError:
            updated = None
    return len(cookies), updated, logged


def _read_window_state() -> dict[str, Any]:
    path = state_file()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def bridge_url() -> str:
    return (get_settings().collect_browser_bridge_url or DEFAULT_BRIDGE_URL).rstrip("/")


#: 弹窗允许打开的地址（只认 BOSS 官方域名，防止被外部地址利用）。
BOSS_HOST = "https://www.zhipin.com"
_ALLOWED_HOSTS = frozenset({"www.zhipin.com", "zhipin.com"})


def safe_boss_url(url: Any) -> str | None:
    """把人/适配器传进来的地址收敛成"只能是 BOSS 官方 HTTPS 地址"；不合规返回 None。

    为什么要校验：登录桥开在宿主机上（能访问本机网络），窗口脚本会直接打开传入地址；
    不校验等于让任何调用方都能借这个窗口打开任意网站。
    """
    if not isinstance(url, str):
        return None
    text = url.strip()
    if not text:
        return None
    try:
        parsed = urlparse(text)
    except ValueError:
        return None
    if parsed.scheme != "https":
        return None
    if (parsed.hostname or "").lower() not in _ALLOWED_HOSTS:
        return None
    return text


def read_window_state() -> tuple[str, str]:
    """读宿主机登录窗口写的状态标记：返回 `(state, message)`。

    state：none / waiting / logged_in / verified / error / expired / closed
    """
    data = _read_window_state()
    return str(data.get("state") or "none"), str(data.get("message") or "")


def cookie_header() -> str:
    """把登录态文件拼成 `k=v; k2=v2` 的 Cookie 头（接口型适配器用）。

    为什么接口适配器也要读这个文件：登录窗口导出的就是同一份 zhipin.com Cookie，
    没道理让人为了"接口采集"再手动复制一遍 BOSS_COOKIE。
    """
    path = cookie_file()
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    cookies = data.get("cookies") if isinstance(data, dict) else data
    if not isinstance(cookies, list):
        return ""
    pairs = [
        f"{item['name']}={item.get('value', '')}"
        for item in cookies
        if isinstance(item, dict) and item.get("name")
    ]
    return "; ".join(pairs)


def read_login_state(*, probe_bridge: bool = True) -> LoginState:
    """Cookie 文件 + 登录窗口标记文件；`probe_bridge` 时再问一下宿主机登录桥在不在。"""
    count, updated, logged = _read_cookie_file()
    window = _read_window_state()
    state = LoginState(
        cookie_count=count,
        updated_at=updated,
        logged_in=logged,
        window=str(window.get("state") or "none"),
        window_message=str(window.get("message") or ""),
        window_since=window.get("started_at"),
    )
    if state.window == "waiting":
        # 窗口开了但太久没动静，说明人走了：别一直显示"正在登录"。
        try:
            age = time.time() - float(window.get("started_ts") or 0)
        except (TypeError, ValueError):
            age = 0
        if age > 600:
            state.window = "expired"
            state.window_message = "登录窗口已经开了很久，重新点「登录 BOSS」再弹一次"
    if probe_bridge:
        try:
            with httpx.Client(timeout=2.0) as client:
                state.bridge = client.get(f"{bridge_url()}/status").status_code == 200
        except Exception:  # noqa: BLE001 - 桥没开是常态，不算错误
            state.bridge = False
    return state


def request_host_login(
    *, timeout: float = 5.0, reason: str = "login", url: str | None = None
) -> dict[str, Any]:
    """叫宿主机把窗口弹出来；桥没开就返回 ok=False（调用方负责把话术讲清楚）。

    `reason`：`login`（常规登录窗口）| `captcha`（过验证码）| `account_risk`（账号异常）；
    `url`：需要让窗口直接打开的 BOSS 地址（只有通过风控的 zhipin.com 链接才会被桥接受）。
    两个都是可选参数：老调用方不传时行为与以前完全一致（打开登录页）。
    """
    payload: dict[str, Any] = {}
    if reason and reason != "login":
        payload["reason"] = reason
    if url:
        payload["url"] = url
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(f"{bridge_url()}/login", json=payload) if payload else client.post(
                f"{bridge_url()}/login"
            )
        if resp.status_code != 200:
            return {"ok": False, "reason": f"登录桥返回 {resp.status_code}", "bridge": bridge_url()}
        return {"ok": True, "bridge": bridge_url(), **(resp.json() or {})}
    except Exception as exc:  # noqa: BLE001 - 桥没开/网络不通都在这里
        logger.warning("请求宿主机登录窗口失败 | error={}", exc)
        return {
            "ok": False,
            "reason": "宿主机登录桥没有运行",
            "bridge": bridge_url(),
            "hint": (
                "宿主机登录桥没有运行：在仓库根目录执行 python backend/scripts/login_bridge.py"
                "（scripts/dev/start-dev.ps1 也会自动带上）"
            ),
        }


__all__ = [
    "BOSS_HOST",
    "LOGIN_COOKIE_HINTS",
    "LoginState",
    "bridge_url",
    "cookie_file",
    "cookie_header",
    "read_login_state",
    "read_window_state",
    "request_host_login",
    "safe_boss_url",
    "state_file",
]
