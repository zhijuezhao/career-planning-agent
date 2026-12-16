"""宿主机登录桥：让容器里的后端能把 BOSS 登录窗口"弹"到你的桌面上。

为什么需要它：后端跑在 Docker 里，容器内的 Chrome 是 Xvfb 虚拟屏，桌面看不到窗口；
容器也没法启动宿主进程。所以宿主机上开一个只监听 127.0.0.1 的小 HTTP 服务，
后端通过 `host.docker.internal:8766` 调它。

接口（只有三个，都只在本机可达）：
    POST /login    拉起登录窗口（已经在等就复用，不重复弹）
    GET  /status   读登录状态（来自 boss_login_state.json）
    POST /close    关掉登录窗口

用法（仓库根目录，宿主机 Python）：
    python backend/scripts/login_bridge.py
    python backend/scripts/login_bridge.py --port 8766

它是可选的：不起也能用，只是采集撞上登录墙时不会自动弹窗，需要你自己跑
`python backend/scripts/boss_login_window.py`。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.core.job_agent.collect.browser.login import read_login_state, safe_boss_url, state_file  # noqa: E402
from scripts.boss_login_window import WINDOW_REASONS  # noqa: E402

SCRIPT = REPO_ROOT / "backend" / "scripts" / "boss_login_window.py"
DEFAULT_PORT = 8766
#: 登录窗口的 Chrome 调试端口（与 boss_login_window.py 的默认值一致）。
WINDOW_CDP_PORT = 9333
_PROCS: dict[str, subprocess.Popen] = {}
_LOCK = threading.Lock()
STARTED_AT: dict[str, float] = {}


def _window_port_open(port: int = WINDOW_CDP_PORT) -> bool:
    """登录窗口那台 Chrome 还开着吗？

    为什么不用 python 进程号判活：窗口脚本拉起 Chrome 后会一直跑，但用户/系统也可能把
    脚本收掉而 Chrome 还挂着；反过来脚本重启也会换 pid。唯一稳定的信号是那个调试端口。
    """
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.0) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001 - 探活失败就当没开
        return False


def _alive(proc: subprocess.Popen | None) -> bool:
    return proc is not None and proc.poll() is None


def _pid_alive(pid: object) -> bool:
    """跨平台探活（保留给 /status 之外的排错用；判窗口是否还在请看端口）。"""
    try:
        pid_int = int(pid)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False
    if sys.platform.startswith("win"):
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid_int)
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid_int, 0)
    except OSError:
        return False
    return True


def _spawn_login_window(extra: list[str] | None = None) -> dict:
    with _LOCK:
        proc = _PROCS.get("login")
        if _alive(proc):
            return {"ok": True, "state": "waiting", "reused": True, "pid": proc.pid}
        # 端口上已经有一台登录 Chrome：直接复用。同一 profile 起第二个 Chrome 只会失败，
        # 用户还会以为"点了没反应"（真机踩坑：旧窗口的 Chrome 还占着 9333）。
        if _window_port_open():
            return {"ok": True, "state": "waiting", "reused": True, "pid": None}
        # 注意：这里刻意不看标记文件里的 pid——那是 Chrome 的 pid，Windows 会回收复用，
        # 拿它判活会得出"窗口还在"的假结论（真机踩坑：点了没反应）。端口才作数。
        args = [sys.executable, str(SCRIPT), *(extra or [])]
        proc = subprocess.Popen(args, cwd=str(REPO_ROOT))
        _PROCS["login"] = proc
        STARTED_AT["login"] = time.time()
        return {"ok": True, "state": "waiting", "reused": False, "pid": proc.pid}


def _close_login_window() -> dict:
    with _LOCK:
        proc = _PROCS.pop("login", None)
    if _alive(proc):
        try:
            if sys.platform.startswith("win"):
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T"],
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            else:
                proc.terminate()
        except Exception:  # noqa: BLE001 - 关不掉也别把 HTTP 打成 500
            pass
        return {"ok": True, "closed": True}
    return {"ok": True, "closed": False}


def _status() -> dict:
    state = read_login_state(probe_bridge=False).as_dict()
    with _LOCK:
        proc = _PROCS.get("login")
    # 端口通着就说明窗口在（哪怕脚本进程换了/退了，Chrome 还开着就能登录）。
    alive = _alive(proc) or _window_port_open()
    state["window_process_alive"] = alive
    if state.get("window") == "waiting" and not alive and not state.get("logged_in"):
        # 标记文件说在等，但端口没了（人关了窗口/崩了）：别让管理端一直转圈。
        state["window"] = "closed"
        state["window_message"] = "登录窗口已关闭，重新点「登录 BOSS」再弹一次"
    return state


def _read_marker() -> dict:
    try:
        return json.loads(Path(state_file()).read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}


def _parse_body(body: bytes) -> dict:
    if not body:
        return {}
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _window_args(payload: dict) -> list[str]:
    """把 `/login` 的请求体翻成窗口脚本参数：`--reason` + 校验过的 `--url`。

    验证码/账号异常场景，后端会带 `reason`（captcha/account_risk）和撞墙页面的 `url`；
    `url` 只认 zhipin.com（`safe_boss_url`），防止借这个宿主机窗口打开任意网站。
    老调用方只发 `args`（或空体）时照旧兼容。
    """
    reason = str(payload.get("reason") or "login").strip()
    if reason not in WINDOW_REASONS:
        reason = "login"
    url = safe_boss_url(payload.get("url"))
    if reason == "login" and not url and isinstance(payload.get("args"), list):
        return [str(item) for item in payload["args"]]
    args = ["--reason", reason]
    if url:
        args += ["--url", url]
    return args


class Handler(BaseHTTPRequestHandler):
    server_version = "BossLoginBridge/1.0"

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - http.server 要求这个名字
        if self.path.rstrip("/") in ("/status", ""):
            self._send(200, _status())
            return
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.rstrip("/")
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if path == "/login":
            payload = _parse_body(body)
            self._send(200, _spawn_login_window(_window_args(payload)))
            return
        if path == "/close":
            self._send(200, _close_login_window())
            return
        self._send(404, {"ok": False, "error": "not found"})

    def log_message(self, fmt: str, *args: object) -> None:  # 别把访问日志刷满终端
        return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="宿主机 BOSS 登录桥（给容器里的后端弹窗用）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)
    # 与登录窗口保持同一个"当前目录"：配置里的 `.state/...` 是相对 `backend/` 写的，
    # 不切过去就会两边读到不同文件（真机踩坑：窗口写着 waiting，桥却说 none）。
    os.chdir(REPO_ROOT / "backend")
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"登录桥已启动：http://{args.host}:{args.port}（Ctrl+C 退出）", flush=True)
    print("容器里的后端通过 host.docker.internal:8766 访问它。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("登录桥已停止", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
