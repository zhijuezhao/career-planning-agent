"""采集专用 Chrome 的按需启停、当日采集上限（S3）与 CDP 客户端（S4.1）。

为什么要有这一层：
- BossHunter 的浏览器门面只负责「操作一个已经在运行的调试 Chrome」，不会替我们启动
  浏览器。此前必须先手动运行 `chrome.exe --remote-debugging-port=9222 ...`。
- 这里把「按需启动、用完关闭」收进来：没有采集任务时 9222 端口是空的；任务来了才
  拉起一个使用**采集专用配置目录**的 Chrome；任务结束（包括出错）后关闭。
- 如果端口上已经有调试 Chrome 在运行（例如你自己打开的），只借用、不关闭。

当日上限：每打开一个岗位详情页计 1 次；一天之内超过上限就停止采集，第二天自动清零。
计数存在本地 JSON 文件里，同一台机器上的多个采集任务共用。

S4.1 起这里还是一个**包**：`cdp.py` 是自研的 CDP 客户端（替代 BossHunter 的 Node 代理），
对外仍从 `app.core.job_agent.collect.browser` 导入，调用方无需改路径。
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from loguru import logger

from app.config import get_settings
from app.core.job_agent.collect.types import SourceUnavailable

from .cdp import (
    CdpClient,
    CdpEndpoint,
    CdpError,
    CdpEvaluationError,
    CdpTimeout,
    CdpUnavailable,
    discover_endpoint,
    endpoint_from_url,
)

_LOCK_GUARD = threading.Lock()
_QUOTA_LOCKS: dict[str, threading.Lock] = {}


def _port_open(port: int) -> bool:
    """127.0.0.1:port 是否有程序在监听（不走系统代理设置）。"""
    import socket

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _close_process(proc: Any) -> None:
    """关闭自己启动的 Chrome：先礼貌关闭（保留登录状态），不听话再强制结束。"""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
                check=False,
            )
            try:
                proc.wait(timeout=8)
                return
            except subprocess.TimeoutExpired:
                pass
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    except Exception as exc:  # noqa: BLE001 - 关闭失败不能盖掉采集本身的结果
        logger.warning("关闭采集 Chrome 失败 | pid={} | {}", getattr(proc, "pid", "?"), exc)


def _find_chrome() -> str:
    candidates: list[str] = []
    if os.name == "nt":
        for root_name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            root = os.environ.get(root_name)
            if root:
                candidates.append(str(Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe"))
    else:
        import shutil

        candidates += [shutil.which(name) or "" for name in ("google-chrome", "chromium", "chromium-browser")]
    return next((path for path in candidates if path and Path(path).is_file()), "")


class DebugChrome:
    """调试 Chrome 的使用计数：第一个使用者负责启动，最后一个离开者负责关闭。

    `popen / port_open / close_proc / sleep` 是进程与端口的出口，测试传入假实现，
    因此单测不会真的启动浏览器。
    """

    def __init__(
        self,
        *,
        chrome_path: str = "",
        profile_dir: str = "",
        port: int = 9222,
        start_timeout_s: float = 20.0,
        sleep: Callable[[float], None] = time.sleep,
        popen: Callable[[list[str]], Any] = subprocess.Popen,
        port_open: Callable[[int], bool] = _port_open,
        close_proc: Callable[[Any], None] = _close_process,
    ) -> None:
        self.chrome_path = chrome_path
        self.profile_dir = profile_dir
        self.port = int(port)
        self.start_timeout_s = float(start_timeout_s)
        self._sleep = sleep
        self._popen = popen
        self._port_open = port_open
        self._close_proc = close_proc
        self._lock = threading.RLock()
        self._users = 0
        self._proc: Any = None

    def is_ready(self) -> bool:
        """调试端口上是否已经有 Chrome 在监听。"""
        return bool(self._port_open(self.port))

    def open(self) -> bool:
        """开始一次使用：浏览器没在运行就启动一个。失败抛 `SourceUnavailable`。"""
        with self._lock:
            if not self.is_ready():
                self._launch()
            self._users += 1
            return True

    def close(self) -> None:
        """结束一次使用：最后一个使用者离开时关闭自己启动的浏览器。"""
        with self._lock:
            if self._users == 0:
                return
            self._users -= 1
            if self._users == 0 and self._proc is not None:
                proc, self._proc = self._proc, None
                self._close_proc(proc)
                if self.is_ready():
                    logger.warning("采集 Chrome 已发出关闭，但端口 {} 仍在监听，请手动检查", self.port)

    def __enter__(self) -> DebugChrome:
        self.open()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _launch(self) -> None:
        if not self.chrome_path:
            raise SourceUnavailable(
                "未找到 Chrome 浏览器：请安装 Chrome，或在 .env 的 COLLECT_BROWSER_CHROME_PATH "
                "填写 chrome.exe 的完整路径"
            )
        # 必须是绝对路径：真机实测 Chrome 158 收到相对路径会立即退出（退出码 0），调试端口不会打开。
        profile = Path(self.profile_dir).expanduser().resolve()
        try:
            profile.mkdir(parents=True, exist_ok=True)
            proc = self._popen(
                [
                    self.chrome_path,
                    f"--remote-debugging-port={self.port}",
                    f"--user-data-dir={profile}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "about:blank",
                ]
            )
        except OSError as exc:
            raise SourceUnavailable(f"Chrome 启动失败：{exc}") from exc
        deadline = time.monotonic() + self.start_timeout_s
        while True:
            if self.is_ready():
                self._proc = proc
                logger.info("采集 Chrome 已启动 | pid={} | port={} | profile={}", proc.pid, self.port, profile)
                return
            code = proc.poll()
            if code is not None:
                self._close_proc(proc)
                raise SourceUnavailable(
                    f"Chrome 启动后立即退出（退出码 {code}），调试端口 {self.port} 未打开；"
                    "请确认 Chrome 可以正常打开，或检查 COLLECT_BROWSER_CHROME_PATH / COLLECT_BROWSER_PROFILE_DIR"
                )
            if time.monotonic() >= deadline:
                break
            self._sleep(0.5)
        self._close_proc(proc)
        raise SourceUnavailable(
            f"Chrome 已启动，但 {int(self.start_timeout_s)} 秒内调试端口 {self.port} 没有就绪，已关闭"
        )


class DailyQuota:
    """当日采集上限：计数保存在本地文件，同机多个任务共用；跨天自动清零。"""

    def __init__(self, path: Path | str, *, limit: int, today: Callable[[], str] | None = None) -> None:
        self.path = Path(path)
        self.limit = max(0, int(limit))
        self._today = today or (lambda: time.strftime("%Y-%m-%d"))
        with _LOCK_GUARD:
            self._lock = _QUOTA_LOCKS.setdefault(str(self.path), threading.Lock())

    def _read(self) -> int:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("date") == self._today():
                return max(0, int(data.get("used") or 0))
        except (OSError, ValueError, TypeError):
            pass  # 文件不存在或损坏：当作今天还没用过
        return 0

    def _write(self, used: int) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"date": self._today(), "used": used}), encoding="utf-8")
        os.replace(tmp, self.path)

    def used(self) -> int:
        with self._lock:
            return self._read()

    def exhausted(self) -> bool:
        return self.used() >= self.limit

    def take(self) -> bool:
        """占用一次额度；返回 False 表示今天的额度已用完。"""
        with self._lock:
            used = self._read()
            if used >= self.limit:
                return False
            self._write(used + 1)
            return True


def default_debug_chrome() -> DebugChrome:
    settings = get_settings()
    return DebugChrome(
        chrome_path=settings.collect_browser_chrome_path or _find_chrome(),
        profile_dir=settings.collect_browser_profile_dir,
        port=settings.collect_browser_port,
        start_timeout_s=settings.collect_browser_start_timeout_s,
    )


def default_daily_quota() -> DailyQuota:
    settings = get_settings()
    return DailyQuota(settings.collect_browser_state_file, limit=settings.collect_browser_daily_cap)


__all__ = [
    "CdpClient",
    "CdpEndpoint",
    "CdpError",
    "CdpEvaluationError",
    "CdpTimeout",
    "CdpUnavailable",
    "DailyQuota",
    "DebugChrome",
    "default_daily_quota",
    "default_debug_chrome",
    "discover_endpoint",
    "endpoint_from_url",
]
