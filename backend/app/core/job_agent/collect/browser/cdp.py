"""自研 CDP 客户端（S4.1）：后端直接用 WebSocket 操作 Chrome，不再经过 Node 代理。

为什么要自己写这一层：
    BossHunter 的 `cdp-proxy.mjs`（3456 端口）本质是把 CDP 的 WebSocket 包成 HTTP，
    因为它的 Python 侧只有 httpx。我们已经有 `websockets`，这层胶水可以省掉；
    省掉之后"跨机器喊话"的端口和常驻进程同时消失（见 docs/自动化采集-重构规划-2026-12-10.md §3）。

设计边界：
    * 只做浏览器原语（建/关标签页、导航、执行 JS、滚动、读页面信息），不含任何 BOSS 业务逻辑；
    * 同步实现：采集适配器跑在线程池里（`anyio.to_thread`），沿用同步语义，不把事件循环掺进来；
    * 失败语义分层：`CdpUnavailable`（连不上/没 Chrome）、`CdpError`（命令被拒）、
      `CdpEvaluationError`（页面脚本自己抛异常）、`CdpTimeout`（等不到响应）。
      上层据此区分"环境没装浏览器"和"页面代码出错"，不再统一报"采集失败"。
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlparse

import httpx
from loguru import logger

#: 默认调试端口。Chrome 也可以从 9229 / 9333 起来，探测顺序由调用方决定。
DEFAULT_DEBUG_PORT = 9222
#: 页面就绪轮询间隔（秒）。0.2s ≈ 20ms 级抖动可忽略，又不会把 Chrome 打死。
READY_POLL_INTERVAL_S = 0.2

#: 四种方向滚动。列表页会监听 `scroll` 事件自己加载下一批，所以"跳到底"比"按像素滚"更有效。
_SCROLL_SCRIPTS: dict[str, str] = {
    "top": "window.scrollTo(0, 0); true",
    "bottom": "window.scrollTo(0, document.body ? document.body.scrollHeight : 0); true",
    "up": "window.scrollBy(0, -window.innerHeight); true",
    "down": "window.scrollBy(0, window.innerHeight); true",
}


class CdpError(RuntimeError):
    """CDP 命令执行失败（Chrome 回了 error）。"""

    def __init__(self, message: str, *, code: int | None = None, method: str | None = None) -> None:
        self.code = code
        self.method = method
        super().__init__(message)


class CdpEvaluationError(CdpError):
    """页面里的 JS 自己抛了异常（不是协议错误）。"""


class CdpTimeout(CdpError):
    """等响应超时（Chrome 卡住、页面长时间不 ready、WS 半死）。"""


class CdpUnavailable(RuntimeError):
    """连不上 Chrome：没启动、端口没开、或调试端口被别的程序占用。"""


@dataclass(frozen=True)
class CdpEndpoint:
    """一个可用的 CDP 端点。`browser` 是 Chrome 自报的版本串，用来确认对面真的是 Chrome。"""

    http_url: str
    ws_url: str
    browser: str = ""

    @property
    def is_chrome(self) -> bool:
        return "Chrome" in self.browser or "Chromium" in self.browser


def normalize_http_url(url: str | None) -> str:
    """`127.0.0.1:9222` / `http://127.0.0.1:9222/` → `http://127.0.0.1:9222`。"""
    text = (url or "").strip().rstrip("/")
    if not text:
        text = f"127.0.0.1:{DEFAULT_DEBUG_PORT}"
    if "://" not in text:
        text = f"http://{text}"
    return text


def discover_endpoint(
    http_url: str | None = None, *, timeout: float = 3.0, transport: httpx.BaseTransport | None = None
) -> CdpEndpoint | None:
    """查 Chrome 的 `/json/version`，拿到可以直接拨的 WebSocket 地址。

    返回 None 的情况（都算"这台机器上没有可用的调试 Chrome"）：
    * 端口没开 / 连不上；
    * 响应不是 200；
    * 响应里没有 `webSocketDebuggerUrl`（说明对面不是 Chrome 的调试端点）。
    """
    base = normalize_http_url(http_url)
    try:
        with httpx.Client(timeout=timeout, trust_env=False, transport=transport) as client:
            resp = client.get(f"{base}/json/version")
    except httpx.HTTPError as exc:
        logger.debug("CDP 探测失败 | url={} | error={}", base, exc)
        return None
    if resp.status_code != 200:
        return None
    try:
        data = resp.json()
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    ws_url = str(data.get("webSocketDebuggerUrl") or "").strip()
    if not ws_url:
        return None
    return CdpEndpoint(http_url=base, ws_url=ws_url, browser=str(data.get("Browser") or ""))


def _default_connect(url: str, **kwargs: Any) -> Any:
    """真实连接：延迟导入，测试与"没装浏览器"的环境不会因为缺依赖而导入失败。"""
    from websockets.sync.client import connect as ws_connect

    return ws_connect(url, **kwargs)


class CdpClient:
    """一个浏览器级 CDP 连接。

    生命周期由调用方持有：`with CdpClient(ws_url) as cdp: ...`。
    用完必须关闭——否则采集结束后 Chrome 里会残留"半开"的调试连接。
    """

    def __init__(
        self,
        ws_url: str,
        *,
        connect: Callable[..., Any] | None = None,
        default_timeout: float = 20.0,
        open_timeout: float = 5.0,
    ) -> None:
        if not (ws_url or "").strip():
            raise CdpUnavailable("CDP WebSocket 地址为空")
        self.ws_url = ws_url.strip()
        self.default_timeout = default_timeout
        self.open_timeout = open_timeout
        self._connect = connect or _default_connect
        self._ws: Any = None
        self._next_id = 0
        # target_id → 扁平化会话 id（flatten=True）。同一标签页复用，避免每次 evaluate 都重复 attach。
        self._sessions: dict[str, str] = {}

    # ── 连接管理 ────────────────────────────────────────────────────────────
    def open(self) -> CdpClient:
        if self._ws is not None:
            return self
        try:
            # max_size=None：`Runtime.evaluate` 返回整页 JSON 时可以超过默认 1MB 上限。
            self._ws = self._connect(self.ws_url, max_size=None, open_timeout=self.open_timeout)
        except Exception as exc:  # noqa: BLE001 - websockets 的异常类型随版本变化，统一归为不可用
            raise CdpUnavailable(f"连接 Chrome 调试端口失败: {exc}") from exc
        return self

    def close(self) -> None:
        ws, self._ws = self._ws, None
        self._sessions.clear()
        if ws is None:
            return
        try:
            ws.close()
        except Exception as exc:  # noqa: BLE001 - 关闭失败不影响调用方
            logger.debug("关闭 CDP 连接时出错（忽略）| error={}", exc)

    @property
    def is_open(self) -> bool:
        return self._ws is not None

    def __enter__(self) -> CdpClient:
        return self.open()

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ── 协议层 ──────────────────────────────────────────────────────────────
    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """发一条 CDP 命令并等它的响应。

        CDP 响应按 `id` 对号；事件（没有 id）和别的 id 一律丢弃——本客户端不做并发，
        所以"丢弃"就是正确行为，不需要排队重放。
        """
        if self._ws is None:
            raise CdpUnavailable("CDP 连接尚未建立（先 open() 或用 with 语句）")
        timeout = self.default_timeout if timeout is None else timeout
        self._next_id += 1
        message_id = self._next_id
        payload: dict[str, Any] = {"id": message_id, "method": method}
        if params is not None:
            payload["params"] = params
        if session_id:
            payload["sessionId"] = session_id
        try:
            self._send(payload)
        except Exception as exc:  # noqa: BLE001 - 发送即断说明连接已废
            raise CdpUnavailable(f"向 Chrome 发送 {method} 失败: {exc}") from exc
        return self._wait_result(message_id, method=method, timeout=timeout)

    def _send(self, payload: dict[str, Any]) -> None:
        self._ws.send(json.dumps(payload, ensure_ascii=False))

    def _wait_result(self, message_id: int, *, method: str, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CdpTimeout(f"等待 {method} 响应超时（{timeout:.1f}s）", method=method)
            try:
                raw = self._ws.recv(timeout=remaining)
            except TimeoutError as exc:
                raise CdpTimeout(f"等待 {method} 响应超时（{timeout:.1f}s）", method=method) from exc
            except Exception as exc:  # noqa: BLE001 - 连接被对端关闭
                raise CdpUnavailable(f"CDP 连接已断开（{method}）: {exc}") from exc
            if not isinstance(raw, (str, bytes)):
                continue
            try:
                message = json.loads(raw)
            except ValueError:
                # 坏帧不致命：继续等本次响应，直到超时。
                logger.debug("CDP 收到无法解析的帧（忽略）| method={}", method)
                continue
            if not isinstance(message, dict) or message.get("id") != message_id:
                continue
            error = message.get("error")
            if isinstance(error, dict):
                raise CdpError(
                    str(error.get("message") or "CDP 命令失败"),
                    code=error.get("code") if isinstance(error.get("code"), int) else None,
                    method=method,
                )
            result = message.get("result")
            return result if isinstance(result, dict) else {}

    # ── 标签页 ──────────────────────────────────────────────────────────────
    def list_targets(self) -> list[dict[str, Any]]:
        result = self.call("Target.getTargets", timeout=5)
        targets = result.get("targetInfos")
        return [t for t in targets if isinstance(t, dict)] if isinstance(targets, list) else []

    def new_tab(self, url: str, *, background: bool = False) -> str | None:
        result = self.call(
            "Target.createTarget",
            {"url": url, "background": bool(background)},
            timeout=30,
        )
        target_id = result.get("targetId")
        return str(target_id) if target_id else None

    def close_tab(self, target_id: str) -> bool:
        if not target_id:
            return False
        try:
            self.call("Target.closeTarget", {"targetId": target_id}, timeout=10)
        except CdpError as exc:
            logger.warning("关闭标签页失败 | target={} | error={}", target_id, exc)
            return False
        finally:
            self._sessions.pop(target_id, None)
        return True

    # ── Cookie：跨机器搬运登录态（S4.3）────────────────────────────────────────
    def cookies(self, *, urls: list[str] | None = None, timeout: float = 10.0) -> list[dict[str, Any]]:
        """读取浏览器 Cookie（`Storage.getCookies`）。带 urls 时只取与这些地址相关的。"""
        params = {"urls": urls} if urls else None
        result = self.call("Storage.getCookies", params, timeout=timeout)
        raw = result.get("cookies")
        return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []

    def set_cookies(self, cookies: list[dict[str, Any]], *, timeout: float = 30.0) -> int:
        """写入 Cookie（`Storage.setCookies`），返回成功写入条数。

        先整批写：正常情况一次搞定。整批被拒时逐条重试——一条过期/不合法的 Cookie
        不该让剩下全部失败（登录态常常是几十条，缺一条关键的就等于没登录）。
        """
        cleaned = [item for item in (cookie_for_set(cookie) for cookie in cookies) if item]
        if not cleaned:
            return 0
        try:
            self.call("Storage.setCookies", {"cookies": cleaned}, timeout=timeout)
            return len(cleaned)
        except CdpError as exc:
            logger.warning("整批写入 Cookie 被拒，改为逐条写入 | error={} | 条数={}", exc, len(cleaned))
        written = 0
        for cookie in cleaned:
            try:
                self.call("Storage.setCookies", {"cookies": [cookie]}, timeout=timeout)
            except CdpError as exc:
                logger.debug("单条 Cookie 写入失败（跳过）| domain={} | error={}", cookie.get("domain"), exc)
                continue
            written += 1
        return written

    def attach(self, target_id: str) -> str:
        """把标签页挂成扁平会话（flatten=True），返回 sessionId。已挂过就复用。"""
        cached = self._sessions.get(target_id)
        if cached:
            return cached
        if not target_id:
            raise CdpError("target_id 为空，无法 attach")
        result = self.call("Target.attachToTarget", {"targetId": target_id, "flatten": True}, timeout=10)
        session_id = str(result.get("sessionId") or "")
        if not session_id:
            raise CdpError(f"attach 标签页失败（未返回 sessionId）: {target_id}")
        self._sessions[target_id] = session_id
        return session_id

    # ── 页面操作 ────────────────────────────────────────────────────────────
    def evaluate(self, target_id: str, expression: str, *, timeout: float | None = None) -> Any:
        """在标签页里执行 JS，按值返回结果（returnByValue + awaitPromise）。"""
        session_id = self.attach(target_id)
        result = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": True,
                "userGesture": False,
                "includeCommandLineAPI": False,
            },
            session_id=session_id,
            timeout=self.default_timeout if timeout is None else timeout,
        )
        details = result.get("exceptionDetails")
        if isinstance(details, dict):
            text = details.get("text") or ""
            exception = details.get("exception")
            if isinstance(exception, dict) and exception.get("description"):
                text = str(exception["description"])
            line = details.get("lineNumber")
            where = f"（第 {line + 1} 行）" if isinstance(line, int) else ""
            raise CdpEvaluationError(f"页面脚本异常{where}: {text or '未知异常'}")
        remote = result.get("result")
        if not isinstance(remote, dict):
            return None
        if "value" in remote:
            return remote["value"]
        return remote.get("unserializableValue")

    def navigate(self, target_id: str, url: str, *, wait: bool = True, timeout: float = 15.0) -> bool:
        """导航到 url。`errorText` 非空即失败（例如 net::ERR_ABORTED）。"""
        session_id = self.attach(target_id)
        result = self.call("Page.navigate", {"url": url}, session_id=session_id, timeout=timeout)
        error_text = str(result.get("errorText") or "").strip()
        if error_text:
            raise CdpError(f"页面导航失败: {error_text}", method="Page.navigate")
        return self.wait_for_load(target_id, timeout=timeout) if wait else True

    def scroll(self, target_id: str, y: int = 0, direction: str = "") -> bool:
        """滚动：`top`/`bottom` 跳到两端，`up`/`down` 按屏滚，否则按像素滚。"""
        script = _SCROLL_SCRIPTS.get(direction)
        if script is None:
            script = f"window.scrollBy(0, {int(y)}); true"
        return self.evaluate(target_id, script) is True

    def page_info(self, target_id: str, *, timeout: float = 5.0) -> dict[str, Any] | None:
        """标题 / 地址 / 就绪状态，用于日志与诊断。"""
        try:
            data = self.evaluate(
                target_id,
                "({title: document.title, url: location.href, ready: document.readyState})",
                timeout=timeout,
            )
        except CdpError as exc:
            logger.debug("读页面信息失败 | target={} | error={}", target_id, exc)
            return None
        return data if isinstance(data, dict) else None

    def screenshot(self, target_id: str, *, timeout: float = 20.0) -> bytes | None:
        """整页截图（PNG 字节）。

        用来在**不弹窗口**的前提下，把"登录页/验证码页长什么样"给你看：
        无窗口模式下没有东西可盯，只能靠截图。
        """
        try:
            result = self.call(
                "Page.captureScreenshot",
                {"format": "png"},
                session_id=self.attach(target_id),
                timeout=timeout,
            )
        except (CdpError, CdpUnavailable) as exc:
            logger.warning("页面截图失败 | target={} | error={}", target_id, exc)
            return None
        data = result.get("data")
        if not isinstance(data, str) or not data:
            return None
        try:
            return base64.b64decode(data)
        except ValueError:
            return None

    def wait_for_load(self, target_id: str, timeout: float = 10.0) -> bool:
        """轮询 `document.readyState === 'complete'`；超时返回 False（不抛异常，交给上层决定）。"""
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            try:
                ready = self.evaluate(target_id, "document.readyState", timeout=5)
            except CdpError as exc:
                logger.debug("轮询页面就绪状态失败 | target={} | error={}", target_id, exc)
                ready = None
            if ready == "complete":
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(READY_POLL_INTERVAL_S)


def endpoint_from_url(url: str | None) -> str:
    """把"人写的地址"收敛成 Chrome 调试端口基址（供配置项直接用）。"""
    base = normalize_http_url(url)
    parsed = urlparse(base)
    return f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else base


#: 回写 Cookie 时允许携带的字段。
#: `Storage.getCookies` 还会给出 size / session / sourcePort 等只读字段，
#: 原样回填会被 CDP 当成非法参数**整批拒绝**，所以写入前必须过滤。
_COOKIE_SET_FIELDS = (
    "name",
    "value",
    "domain",
    "path",
    "expires",
    "httpOnly",
    "secure",
    "sameSite",
    "priority",
    "sourceScheme",
    "sourcePort",
)
_SAME_SITE_VALUES = ("Strict", "Lax", "None", "unspecified")


def cookie_for_set(cookie: dict[str, Any]) -> dict[str, Any] | None:
    """把一条读出来的 Cookie 收敛成可写入的形状；缺关键字段就返回 None（跳过）。"""
    if not isinstance(cookie, dict):
        return None
    name = str(cookie.get("name") or "").strip()
    value = cookie.get("value")
    domain = str(cookie.get("domain") or "").strip()
    if not name or value is None or not domain:
        return None
    cleaned: dict[str, Any] = {
        "name": name,
        "value": str(value),
        "domain": domain,
        "path": str(cookie.get("path") or "/"),
        "secure": bool(cookie.get("secure")),
        "httpOnly": bool(cookie.get("httpOnly")),
    }
    expires = cookie.get("expires")
    # 会话 Cookie 的 expires 是 -1/0 或缺失：写入时不带这个字段，让它继续是会话 Cookie。
    if isinstance(expires, (int, float)) and not isinstance(expires, bool) and expires > 0:
        cleaned["expires"] = float(expires)
    same_site = str(cookie.get("sameSite") or "").strip()
    if same_site in _SAME_SITE_VALUES:
        cleaned["sameSite"] = same_site
    priority = str(cookie.get("priority") or "").strip()
    if priority:
        cleaned["priority"] = priority
    return cleaned


def cookies_for_domain(cookies: list[dict[str, Any]], domain: str = "zhipin.com") -> list[dict[str, Any]]:
    """只保留该站点自己的 Cookie（不把别的站点登录态一起搬走）。"""
    target = domain.lower()
    return [c for c in cookies if isinstance(c, dict) and target in str(c.get("domain") or "").lower()]
