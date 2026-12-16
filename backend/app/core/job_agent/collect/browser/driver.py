"""浏览器驱动（S4.2）：把"启动浏览器"和"用 CDP 操作它"合成一个可替换的入口。

为什么要有 driver 这一层：
    适配器只关心"能不能开页、读页、关页"，不关心浏览器是自己起的还是容器里起的。
    把这两件事分开之后，**部署形态换一次只改 driver 的实现，适配器一行不动**：
      * 宿主模式：`DebugChrome`（本机 Chrome + 采集专用 profile）；
      * 容器模式（S4.3）：容器内的 chromium（xvfb 显示 + 采集专用 profile 卷）。

生命周期：
    `ready()` 只做"发现端点 + 建连"，幂等；`close()` 断开 CDP 连接。
    浏览器进程本身由 `chrome.open()/close()` 管——两层各管一件事，便于单独排查：
    端口没开 = 浏览器没起来；端口开了但 ready 失败 = 对面不是 Chrome 调试端点。
"""

from __future__ import annotations

from typing import Any, Callable

from loguru import logger

from app.core.job_agent.collect.browser.cdp import (
    CdpClient,
    CdpEndpoint,
    CdpError,
    CdpUnavailable,
    discover_endpoint,
)
from app.core.job_agent.collect.types import SourceUnavailable


def _target_port(chrome: Any) -> int:
    port = getattr(chrome, "port", None)
    if isinstance(port, int) and port > 0:
        return port
    return 9222


class CdpDriver:
    """一个浏览器实例的 CDP 驱动。

    `chrome` 只需要提供 `open/close/is_ready/port`（`DebugChrome` 已满足），
    因此宿主与容器两种启动方式可以共用同一套 CDP 操作。
    """

    def __init__(
        self,
        chrome: Any,
        *,
        connect: Callable[..., Any] | None = None,
        default_timeout: float = 20.0,
    ) -> None:
        self.chrome = chrome
        self._connect = connect
        self._default_timeout = default_timeout
        self._client: CdpClient | None = None
        self._endpoint: CdpEndpoint | None = None

    # ── 生命周期 ────────────────────────────────────────────────────────────
    @property
    def port(self) -> int:
        return _target_port(self.chrome)

    @property
    def endpoint(self) -> CdpEndpoint | None:
        return self._endpoint

    def ready(self) -> bool:
        """发现 Chrome 调试端点并建连；成功后可反复调用。"""
        if self._client is not None and self._client.is_open:
            return True
        endpoint = discover_endpoint(f"127.0.0.1:{self.port}")
        if endpoint is None:
            logger.warning("调试端口 {} 上没有可用的 Chrome 端点（是否已启动？）", self.port)
            return False
        client = CdpClient(
            endpoint.ws_url,
            connect=self._connect,
            default_timeout=self._default_timeout,
        )
        try:
            client.open()
        except CdpUnavailable as exc:
            logger.warning("连接 Chrome 调试端点失败 | {} | error={}", endpoint.ws_url, exc)
            return False
        self._endpoint = endpoint
        self._client = client
        logger.info("采集浏览器已就绪 | {} | {}", endpoint.browser or "unknown", endpoint.ws_url)
        return True

    def close(self) -> None:
        client, self._client = self._client, None
        self._endpoint = None
        if client is not None:
            client.close()

    def __enter__(self) -> CdpDriver:
        if not self.ready():
            raise SourceUnavailable("采集浏览器不可用：调试端口上找不到 Chrome（先确认浏览器已启动）")
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _require(self) -> CdpClient:
        if self._client is None or not self._client.is_open:
            raise SourceUnavailable("采集浏览器尚未就绪（driver.ready() 未调用或已失败）")
        return self._client

    # ── 与 BrowserFacade 同名同签名的操作 ───────────────────────────────────
    def new_tab(self, url: str, background: bool = False) -> str | None:
        return self._require().new_tab(url, background=background)

    def navigate(self, target_id: str, url: str) -> bool:
        try:
            return self._require().navigate(target_id, url)
        except (CdpError, CdpUnavailable) as exc:
            logger.warning("页面导航失败 | target={} | url={} | error={}", target_id, url, exc)
            return False

    def evaluate(self, target_id: str, expression: str, timeout: float = 30) -> Any:
        try:
            return self._require().evaluate(target_id, expression, timeout=timeout)
        except (CdpError, CdpUnavailable) as exc:
            logger.warning("页面求值失败 | target={} | expression={} | error={}", target_id, expression[:60], exc)
            return None

    def wait_for_load(self, target_id: str, timeout: float = 10.0) -> bool:
        try:
            return self._require().wait_for_load(target_id, timeout=timeout)
        except (CdpError, CdpUnavailable) as exc:
            logger.warning("等待页面就绪失败 | target={} | error={}", target_id, exc)
            return False

    def close_tab(self, target_id: str) -> bool:
        if self._client is None or not self._client.is_open:
            return False
        return self._client.close_tab(target_id)

    def scroll(self, target_id: str, y: int = 0, direction: str = "") -> bool:
        if self._client is None or not self._client.is_open:
            return False
        return self._client.scroll(target_id, y=y, direction=direction)

    def screenshot(self, target_id: str) -> bytes | None:
        """截当前标签页（无窗口模式下唯一能"看见"页面的方式）。"""
        if self._client is None or not self._client.is_open:
            return None
        try:
            return self._client.screenshot(target_id)
        except (CdpError, CdpUnavailable) as exc:
            logger.warning("页面截图失败 | target={} | error={}", target_id, exc)
            return None

    def set_cookies(self, cookies: list[dict[str, Any]]) -> int:
        """写入 Cookie（登录态注入）。浏览器没连上时返回 0，不抛异常打断采集。"""
        if self._client is None or not self._client.is_open:
            return 0
        try:
            return self._client.set_cookies(cookies)
        except (CdpError, CdpUnavailable) as exc:
            logger.warning("写入 Cookie 失败 | error={}", exc)
            return 0


__all__ = ["CdpDriver"]
