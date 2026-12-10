"""自研 CDP 客户端（S4.1）：全部用例都不连真实 Chrome。

每个用例对应一个"必须能被证伪"的错误实现：
- 响应对号错（把事件或别的命令的响应当成自己的）；
- 命令被拒却当成成功（`error` 被忽略）；
- 页面脚本抛异常却返回 None（把"业务错误"和"空值"混为一谈）；
- 每次 evaluate 都重复 attach（会话不缓存）；
- 导航 errorText 被忽略（把断网当成功）；
- 超时/断连没有明确区分（上层无法判断"环境问题"还是"页面问题"）。

最后一组用真实 WebSocket 服务验证帧格式，证明"不经 Node 代理也能说话"。
"""

from __future__ import annotations

import json
import threading
from typing import Any

import httpx
import pytest
from app.core.job_agent.collect.browser import cdp as cdp_module
from app.core.job_agent.collect.browser.cdp import (
    CdpClient,
    CdpEndpoint,
    CdpError,
    CdpEvaluationError,
    CdpTimeout,
    CdpUnavailable,
    cookie_for_set,
    cookies_for_domain,
    discover_endpoint,
    endpoint_from_url,
    normalize_http_url,
)

SESSION = "SESSION-1"


# ── 假 WebSocket ────────────────────────────────────────────────────────────
class FakeWs:
    """按 method 脚本应答的假连接：记录发出的帧，按需排队返回。"""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self._frames: list[str] = []
        self.sent: list[dict[str, Any]] = []
        self.closed = False
        self.send_error: Exception | None = None
        self.recv_error: Exception | None = None

    def send(self, raw: str) -> None:
        if self.send_error is not None:
            raise self.send_error
        request = json.loads(raw)
        self.sent.append(request)
        response = self._handler(request) if self._handler else None
        frames = response if isinstance(response, list) else [response]
        for item in frames:
            if item is None:
                continue
            # dict → 正常帧；str → 原样投喂（用来模拟"坏帧/非 JSON 帧"）
            self._frames.append(item if isinstance(item, str) else json.dumps(item, ensure_ascii=False))

    def recv(self, timeout: float | None = None) -> str:
        if self.recv_error is not None:
            raise self.recv_error
        if not self._frames:
            raise TimeoutError("no frame")
        return self._frames.pop(0)

    def close(self) -> None:
        self.closed = True


def default_handler(request: dict[str, Any]) -> dict[str, Any]:
    method = request["method"]
    if method == "Target.attachToTarget":
        return {"id": request["id"], "result": {"sessionId": SESSION}}
    if method == "Runtime.evaluate":
        return {"id": request["id"], "result": {"result": {"type": "string", "value": "complete"}}}
    return {"id": request["id"], "result": {}}


def make_client(handler: Any = default_handler) -> tuple[CdpClient, FakeWs]:
    ws = FakeWs(handler)
    client = CdpClient("ws://127.0.0.1:9222/devtools/browser/abc", connect=lambda *a, **kw: ws)
    client.open()
    return client, ws


# ── 协议层 ──────────────────────────────────────────────────────────────────
def test_call_returns_result_and_numbers_ids_from_one() -> None:
    client, ws = make_client()
    assert client.call("Target.getTargets") == {}
    assert client.call("Target.getTargets") == {}
    assert [frame["id"] for frame in ws.sent] == [1, 2]


def test_call_skips_events_and_foreign_responses() -> None:
    """事件没有 id、别的 id 也不是自己的响应：都丢掉，只等自己那一条。"""

    def handler(request: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {"method": "Page.loadEventFired", "params": {}},  # 事件
            {"id": 999, "result": {"wrong": True}},  # 别人的响应
            {"id": request["id"], "result": {"ok": True}},
        ]

    client, _ = make_client(handler)
    assert client.call("Page.enable") == {"ok": True}


def test_broken_frame_is_ignored_not_fatal() -> None:
    def handler(request: dict[str, Any]) -> list[Any]:
        return ["not-json{", {"id": request["id"], "result": {"ok": True}}]

    client, _ = make_client(handler)
    assert client.call("Page.enable") == {"ok": True}


def test_cdp_error_response_raises_with_code() -> None:
    def handler(request: dict[str, Any]) -> dict[str, Any]:
        return {"id": request["id"], "error": {"code": -32601, "message": "'Foo.bar' wasn't found"}}

    client, _ = make_client(handler)
    with pytest.raises(CdpError) as excinfo:
        client.call("Foo.bar")
    assert excinfo.value.code == -32601
    assert "wasn't found" in str(excinfo.value)
    assert excinfo.value.method == "Foo.bar"


def test_timeout_is_distinct_from_connection_loss() -> None:
    client, _ = make_client(lambda request: None)  # 永不回应
    with pytest.raises(CdpTimeout):
        client.call("Runtime.evaluate", timeout=0.05)


def test_connection_loss_raises_unavailable() -> None:
    ws = FakeWs(default_handler)
    ws.recv_error = ConnectionError("socket closed")
    client = CdpClient("ws://127.0.0.1:9222/x", connect=lambda *a, **kw: ws)
    client.open()
    with pytest.raises(CdpUnavailable):
        client.call("Target.getTargets")


def test_open_failure_is_unavailable() -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise OSError("connect failed")

    client = CdpClient("ws://127.0.0.1:9222/x", connect=refuse)
    with pytest.raises(CdpUnavailable):
        client.open()
    assert client.is_open is False


def test_call_before_open_is_unavailable() -> None:
    client = CdpClient("ws://127.0.0.1:9222/x", connect=lambda *a, **kw: FakeWs(default_handler))
    with pytest.raises(CdpUnavailable):
        client.call("Target.getTargets")


def test_open_is_idempotent_and_close_twice_is_safe() -> None:
    calls: list[str] = []
    ws = FakeWs(default_handler)

    def connect(url: str, **kwargs: Any) -> FakeWs:
        calls.append(url)
        return ws

    client = CdpClient("ws://127.0.0.1:9222/x", connect=connect)
    client.open()
    client.open()
    assert calls == ["ws://127.0.0.1:9222/x"]
    client.close()
    client.close()
    assert ws.closed is True
    assert client.is_open is False


# ── 标签页 ──────────────────────────────────────────────────────────────────
def test_new_tab_returns_target_id_and_passes_background() -> None:
    def handler(request: dict[str, Any]) -> dict[str, Any]:
        return {"id": request["id"], "result": {"targetId": "T-1"}}

    client, ws = make_client(handler)
    assert client.new_tab("https://www.zhipin.com/", background=True) == "T-1"
    frame = ws.sent[-1]
    assert frame["method"] == "Target.createTarget"
    assert frame["params"] == {"url": "https://www.zhipin.com/", "background": True}


def test_new_tab_without_target_id_returns_none() -> None:
    client, _ = make_client(lambda request: {"id": request["id"], "result": {}})
    assert client.new_tab("about:blank") is None


def test_close_tab_true_and_drops_cached_session() -> None:
    client, ws = make_client()
    client.attach("T-1")
    assert client.close_tab("T-1") is True
    assert ws.sent[-1] == {"id": 2, "method": "Target.closeTarget", "params": {"targetId": "T-1"}}
    # 关掉之后再评估，必须重新 attach（不能复用已失效的 session）
    client.evaluate("T-1", "1+1")
    attaches = [f for f in ws.sent if f["method"] == "Target.attachToTarget"]
    assert len(attaches) == 2


def test_close_tab_failure_returns_false_not_raise() -> None:
    def handler(request: dict[str, Any]) -> dict[str, Any]:
        return {"id": request["id"], "error": {"code": -32602, "message": "No target with given id found"}}

    client, _ = make_client(handler)
    assert client.close_tab("T-missing") is False


def test_attach_without_session_id_raises() -> None:
    client, _ = make_client(lambda request: {"id": request["id"], "result": {}})
    with pytest.raises(CdpError):
        client.attach("T-1")


# ── evaluate ────────────────────────────────────────────────────────────────
def test_evaluate_sends_return_by_value_and_await_promise() -> None:
    client, ws = make_client()
    client.evaluate("T-1", "1+1")
    frame = ws.sent[-1]
    assert frame["method"] == "Runtime.evaluate"
    assert frame["sessionId"] == SESSION
    params = frame["params"]
    assert params["returnByValue"] is True
    assert params["awaitPromise"] is True
    assert params["expression"] == "1+1"


def test_evaluate_returns_value_and_undefined_as_none() -> None:
    def handler(request: dict[str, Any]) -> dict[str, Any]:
        if request["method"] == "Target.attachToTarget":
            return {"id": request["id"], "result": {"sessionId": SESSION}}
        return {"id": request["id"], "result": {"result": {"type": "undefined"}}}

    client, _ = make_client(handler)
    assert client.evaluate("T-1", "undefined") is None

    client2, _ = make_client(
        lambda request: (
            {"id": request["id"], "result": {"sessionId": SESSION}}
            if request["method"] == "Target.attachToTarget"
            else {"id": request["id"], "result": {"result": {"type": "number", "value": 42}}}
        )
    )
    assert client2.evaluate("T-1", "42") == 42


def test_evaluate_unserializable_value_is_returned_as_text() -> None:
    def handler(request: dict[str, Any]) -> dict[str, Any]:
        if request["method"] == "Target.attachToTarget":
            return {"id": request["id"], "result": {"sessionId": SESSION}}
        return {"id": request["id"], "result": {"result": {"type": "number", "unserializableValue": "-0"}}}

    client, _ = make_client(handler)
    assert client.evaluate("T-1", "-0") == "-0"


def test_evaluate_page_exception_raises_with_description() -> None:
    def handler(request: dict[str, Any]) -> dict[str, Any]:
        if request["method"] == "Target.attachToTarget":
            return {"id": request["id"], "result": {"sessionId": SESSION}}
        return {
            "id": request["id"],
            "result": {
                "result": {"type": "object", "subtype": "error"},
                "exceptionDetails": {
                    "text": "Uncaught",
                    "lineNumber": 4,
                    "exception": {"description": "TypeError: Cannot read properties of null (reading 'x')"},
                },
            },
        }

    client, _ = make_client(handler)
    with pytest.raises(CdpEvaluationError) as excinfo:
        client.evaluate("T-1", "null.x")
    assert "第 5 行" in str(excinfo.value)
    assert "TypeError" in str(excinfo.value)


def test_attach_is_cached_across_evaluations() -> None:
    client, ws = make_client()
    client.evaluate("T-1", "1")
    client.evaluate("T-1", "2")
    attaches = [f for f in ws.sent if f["method"] == "Target.attachToTarget"]
    assert len(attaches) == 1


# ── navigate / 就绪 / 滚动 ──────────────────────────────────────────────────
def test_navigate_error_text_raises() -> None:
    def handler(request: dict[str, Any]) -> dict[str, Any]:
        if request["method"] == "Target.attachToTarget":
            return {"id": request["id"], "result": {"sessionId": SESSION}}
        return {"id": request["id"], "result": {"frameId": "F", "errorText": "net::ERR_ABORTED"}}

    client, _ = make_client(handler)
    with pytest.raises(CdpError) as excinfo:
        client.navigate("T-1", "https://www.zhipin.com/", wait=False)
    assert "ERR_ABORTED" in str(excinfo.value)


def test_navigate_wait_false_does_not_poll() -> None:
    def handler(request: dict[str, Any]) -> dict[str, Any]:
        if request["method"] == "Target.attachToTarget":
            return {"id": request["id"], "result": {"sessionId": SESSION}}
        return {"id": request["id"], "result": {"frameId": "F"}}

    client, ws = make_client(handler)
    assert client.navigate("T-1", "https://www.zhipin.com/", wait=False) is True
    assert [f["method"] for f in ws.sent].count("Runtime.evaluate") == 0


def test_navigate_waits_until_document_complete() -> None:
    states = iter(["loading", "interactive", "complete"])

    def handler(request: dict[str, Any]) -> dict[str, Any]:
        if request["method"] == "Target.attachToTarget":
            return {"id": request["id"], "result": {"sessionId": SESSION}}
        if request["method"] == "Page.navigate":
            return {"id": request["id"], "result": {"frameId": "F"}}
        return {"id": request["id"], "result": {"result": {"type": "string", "value": next(states)}}}

    client, ws = make_client(handler)
    assert client.navigate("T-1", "https://www.zhipin.com/", timeout=3) is True
    evaluates = [f for f in ws.sent if f["method"] == "Runtime.evaluate"]
    assert len(evaluates) == 3


def test_wait_for_load_returns_false_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cdp_module, "READY_POLL_INTERVAL_S", 0.01)

    def handler(request: dict[str, Any]) -> dict[str, Any]:
        if request["method"] == "Target.attachToTarget":
            return {"id": request["id"], "result": {"sessionId": SESSION}}
        return {"id": request["id"], "result": {"result": {"type": "string", "value": "loading"}}}

    client, _ = make_client(handler)
    assert client.wait_for_load("T-1", timeout=0.05) is False


def test_scroll_direction_and_pixels() -> None:
    client, ws = make_client()

    def last_expression() -> str:
        return ws.sent[-1]["params"]["expression"]

    client.scroll("T-1", direction="down")
    assert "scrollBy(0, window.innerHeight)" in last_expression()
    client.scroll("T-1", direction="up")
    assert "scrollBy(0, -window.innerHeight)" in last_expression()
    client.scroll("T-1", direction="top")
    assert "scrollTo(0, 0)" in last_expression(), "top 必须回到页首，而不是当成向下滚"
    client.scroll("T-1", direction="bottom")
    assert "scrollTo(0, document.body" in last_expression(), "bottom 必须跳到页尾"
    client.scroll("T-1", y=300)
    assert "scrollBy(0, 300)" in last_expression()


def test_page_info_returns_dict_and_swallows_cdp_error() -> None:
    def handler(request: dict[str, Any]) -> dict[str, Any]:
        if request["method"] == "Target.attachToTarget":
            return {"id": request["id"], "result": {"sessionId": SESSION}}
        return {
            "id": request["id"],
            "result": {"result": {"type": "object", "value": {"title": "t", "url": "u", "ready": "complete"}}},
        }

    client, _ = make_client(handler)
    assert client.page_info("T-1") == {"title": "t", "url": "u", "ready": "complete"}

    client2, _ = make_client(lambda request: {"id": request["id"], "error": {"code": -32000, "message": "gone"}})
    assert client2.page_info("T-1") is None


# ── Cookie：跨机器搬运登录态 ─────────────────────────────────────────────────
CONSOLE_COOKIE = {
    "name": "bst",
    "value": "session-value",
    "domain": ".zhipin.com",
    "path": "/",
    "expires": 1790000000.5,
    "size": 22,  # 只读字段：回填会被整批拒绝
    "httpOnly": True,
    "secure": True,
    "session": False,
    "sameSite": "Lax",
    "sourcePort": 443,
    "sourceScheme": "Secure",
}


def test_cookie_for_set_drops_readonly_fields_and_session_expiry() -> None:
    cookie = {**CONSOLE_COOKIE, "expires": -1}  # 会话 Cookie
    cleaned = cookie_for_set(cookie)
    assert cleaned is not None
    assert "size" not in cleaned and "session" not in cleaned, "只读字段必须剔除，否则整批写入被拒"
    assert "expires" not in cleaned, "会话 Cookie 不能带 -1，否则会被当成已过期"
    assert cleaned["httpOnly"] is True and cleaned["secure"] is True
    assert cleaned["sameSite"] == "Lax"


def test_cookie_for_set_requires_name_value_and_domain() -> None:
    assert cookie_for_set({**CONSOLE_COOKIE, "name": " "}) is None
    assert cookie_for_set({**CONSOLE_COOKIE, "value": None}) is None
    assert cookie_for_set({**CONSOLE_COOKIE, "domain": ""}) is None


def test_cookies_for_domain_keeps_only_the_target_site() -> None:
    cookies = [
        CONSOLE_COOKIE,
        {**CONSOLE_COOKIE, "domain": ".other-site.com", "name": "other"},
        {**CONSOLE_COOKIE, "domain": "www.zhipin.com"},
    ]
    assert [c["name"] for c in cookies_for_domain(cookies)] == ["bst", "bst"]


def test_set_cookies_writes_the_batch_in_one_call() -> None:
    client, ws = make_client()
    assert client.set_cookies([CONSOLE_COOKIE, {**CONSOLE_COOKIE, "name": "wt2"}]) == 2
    assert ws.sent[-1]["method"] == "Storage.setCookies"
    assert len(ws.sent[-1]["params"]["cookies"]) == 2


def test_set_cookies_falls_back_to_one_by_one_when_the_batch_is_rejected() -> None:
    def handler(request: dict[str, Any]) -> dict[str, Any]:
        cookies = request.get("params", {}).get("cookies", [])
        if len(cookies) > 1:
            return {"id": request["id"], "error": {"code": -32602, "message": "Invalid cookie fields"}}
        if cookies and cookies[0].get("name") == "bad":
            return {"id": request["id"], "error": {"code": -32602, "message": "Invalid cookie"}}
        return {"id": request["id"], "result": {}}

    client, ws = make_client(handler)
    written = client.set_cookies([CONSOLE_COOKIE, {**CONSOLE_COOKIE, "name": "bad"}, {**CONSOLE_COOKIE, "name": "ok"}])

    assert written == 2, "一条坏 Cookie 不能让其它条一起失败"
    assert len([f for f in ws.sent if f["method"] == "Storage.setCookies"]) == 4


# ── 端点发现 ────────────────────────────────────────────────────────────────
def test_normalize_http_url_adds_scheme_and_strips_slash() -> None:
    assert normalize_http_url("127.0.0.1:9222") == "http://127.0.0.1:9222"
    assert normalize_http_url("http://127.0.0.1:9222/") == "http://127.0.0.1:9222"
    assert normalize_http_url("") == "http://127.0.0.1:9222"


def test_endpoint_from_url_keeps_only_origin() -> None:
    assert endpoint_from_url("http://127.0.0.1:9222/json/version") == "http://127.0.0.1:9222"


def _version_transport(payload: Any, status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handler)


def test_discover_endpoint_returns_ws_url() -> None:
    transport = _version_transport(
        {
            "Browser": "Chrome/158.0.8127.37",
            "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/abc",
        }
    )
    endpoint = discover_endpoint("127.0.0.1:9222", transport=transport)
    assert isinstance(endpoint, CdpEndpoint)
    assert endpoint.ws_url == "ws://127.0.0.1:9222/devtools/browser/abc"
    assert endpoint.is_chrome is True


def test_discover_endpoint_none_when_not_chrome_or_not_ready() -> None:
    assert discover_endpoint("127.0.0.1:9222", transport=_version_transport({"Browser": "Node/v22"})) is None
    assert discover_endpoint("127.0.0.1:9222", transport=_version_transport({"Browser": "Chrome"}), timeout=1) is None
    assert discover_endpoint("127.0.0.1:9222", transport=_version_transport({"x": 1}, status=500)) is None

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    assert discover_endpoint("127.0.0.1:9222", transport=httpx.MockTransport(boom), timeout=1) is None


# ── 真实 WebSocket：证明"不经 Node 代理也能说话" ────────────────────────────
def test_real_websocket_roundtrip() -> None:
    ws_server = pytest.importorskip("websockets.sync.server")
    received: list[dict[str, Any]] = []

    def handler(connection: Any) -> None:
        try:
            for raw in connection:
                request = json.loads(raw)
                received.append(request)
                if request["method"] == "Target.attachToTarget":
                    result: dict[str, Any] = {"sessionId": SESSION}
                elif request["method"] == "Runtime.evaluate":
                    result = {"result": {"type": "number", "value": 7}}
                else:
                    result = {}
                connection.send(json.dumps({"id": request["id"], "result": result}))
        except Exception:  # noqa: BLE001 - 客户端断开即结束
            return

    server = ws_server.serve(handler, "127.0.0.1", 0)
    port = server.socket.getsockname()[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = CdpClient(f"ws://127.0.0.1:{port}/devtools/browser/fake", open_timeout=5, default_timeout=5)
        with client:
            assert client.evaluate("T-1", "1+1") == 7
        assert [f["method"] for f in received] == ["Target.attachToTarget", "Runtime.evaluate"]
        assert received[1]["sessionId"] == SESSION
    finally:
        server.shutdown()
        thread.join(timeout=2)
