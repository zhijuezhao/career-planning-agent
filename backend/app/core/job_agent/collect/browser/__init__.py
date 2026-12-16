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
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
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
    cookie_for_set,
    cookies_for_domain,
    discover_endpoint,
    endpoint_from_url,
)

_LOCK_GUARD = threading.Lock()
_QUOTA_LOCKS: dict[str, threading.Lock] = {}
#: 关闭浏览器后等待端口释放的上限（秒）。
CLOSE_WAIT_S = 5.0
_LOCK_NAMES = ("SingletonLock", "SingletonCookie", "SingletonSocket")

# ---------------------------------------------------------------------------
# 浏览器单飞（S5.1）
# 一台机器只有一个采集浏览器（一个端口、一个 profile）。两个任务同时跑会互相抢页面：
# S5 真机复现——任务 #88 抢在 #86 的浏览器上跑，两边交替导航，最终 #88 失败。
# 因此同一时刻只允许一个任务持有浏览器；第二个任务立刻失败并说清"谁在占用"。
# ---------------------------------------------------------------------------
_OWNER_GUARD = threading.Lock()
_OWNER: int | None = None
_OWNER_DEPTH = 0


class BrowserBusy(SourceUnavailable):
    """另一个任务正占用采集浏览器（表现是"现在不能采集"，不是程序错误）。"""


def acquire_browser(owner: int | None) -> None:
    """占用采集浏览器；同一个任务可重复占用（计数），别的任务直接报错。"""
    global _OWNER, _OWNER_DEPTH
    with _OWNER_GUARD:
        if _OWNER is None:
            _OWNER = owner
            _OWNER_DEPTH = 1
            return
        if _OWNER == owner:
            _OWNER_DEPTH += 1
            return
        holder = _OWNER
    raise BrowserBusy(
        f"已有采集任务正在使用浏览器（任务 #{holder}）。同一时刻只允许一个采集任务，"
        "请等它结束后再点「立即跑」"
    )


def release_browser(owner: int | None) -> None:
    global _OWNER, _OWNER_DEPTH
    with _OWNER_GUARD:
        if _OWNER is None or _OWNER != owner:
            return
        _OWNER_DEPTH -= 1
        if _OWNER_DEPTH <= 0:
            _OWNER = None
            _OWNER_DEPTH = 0


def browser_owner() -> int | None:
    with _OWNER_GUARD:
        return _OWNER


def _port_open(port: int) -> bool:
    """127.0.0.1:port 是否有程序在监听（不走系统代理设置）。"""
    import socket

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _remove_lock_files(profile: Path) -> None:
    """清掉 Singleton* 杂项文件（不判断归属：调用方保证"这个 profile 现在没人用"）。"""
    if not profile.is_dir():
        return
    for name in _LOCK_NAMES:
        try:
            (profile / name).unlink()
        except OSError:
            continue


def _pid_alive(pid: int) -> bool:
    """判断进程是否还活着。

    Windows 上**不能**用 `os.kill(pid, 0)`：CPython 在 Windows 把它当"带退出码结束进程"
    实现，探活会直接把那个进程杀掉（实测把 pytest 自己干掉了）。改用打开句柄的方式。
    """
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        process_query_limited_information = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(  # type: ignore[attr-defined]
            process_query_limited_information, False, int(pid)
        )
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)  # type: ignore[attr-defined]
        return True
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _lock_owner(profile: Path, readlink: Callable[[Path], str] | None = None) -> tuple[str, int | None]:
    """读 Chrome 的单例锁：`SingletonLock` 是指向 `<主机名>-<pid>` 的符号链接。"""
    read_link = readlink or os.readlink
    try:
        target = read_link(profile / "SingletonLock")
    except OSError:
        return "", None
    host, _, pid_text = target.rpartition("-")
    try:
        return host, int(pid_text)
    except ValueError:
        return host, None


def _clear_stale_profile_lock(profile: Path, readlink: Callable[[Path], str] | None = None) -> None:
    """清掉上次异常退出（或容器重建）留下的 profile 锁。

    为什么必须有这一步：Chrome 的锁里记着"主机名 + pid"。容器重建后**主机名变了**
    （旧的是容器 id），Chrome 就认定"另一个电脑正在用这个 profile"，永远拒绝启动，
    报 "profile appears to be in use by another Chromium process on another computer"。
    真机复现：重建容器后每次采集都超时，手动删锁才恢复。

    只有"锁的主机名不是本机"或"pid 已经不存在"时才清；同机同 pid 还活着的锁不动。
    """
    if not profile.is_dir():
        return
    host, pid = _lock_owner(profile, readlink)
    if not host and pid is None:
        return  # 没有锁（或锁不是符号链接），无需处理
    hostname = socket.gethostname()
    if host == hostname and pid is not None:
        if _pid_alive(pid):
            raise SourceUnavailable(
                f"采集配置目录正被另一个进程使用（pid={pid}）：请关闭那个 Chrome，或换一个 "
                "COLLECT_BROWSER_PROFILE_DIR"
            )
    for name in _LOCK_NAMES:
        try:
            (profile / name).unlink()
        except OSError:
            continue
    logger.warning(
        "清理了残留的 profile 锁 | profile={} | 旧锁={}-{}", profile, host or "?", pid if pid is not None else "?"
    )


def _spawn(args: list[str]) -> Any:
    """启动采集浏览器进程。

    POSIX 上放进**独立进程组**：容器里 Chrome 是被 `xvfb-run` 包起来的，只给包装进程发
    SIGTERM 会留下一个孤儿 chromium 继续占着 profile，下一次启动直接报
    "profile appears to be in use"（真机复现过）。进了进程组才能一次收掉整棵树。
    """
    if os.name == "nt":
        return subprocess.Popen(args)
    return subprocess.Popen(args, start_new_session=True)


def _close_process(proc: Any) -> None:
    """关闭自己启动的 Chrome：先礼貌关闭（保留登录状态），不听话再强制结束。"""
    try:
        if os.name == "nt":
            # /T：连子进程一起结束，否则 chrome.exe 的子进程会留下来
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T"],
                capture_output=True,
                timeout=10,
                check=False,
            )
            try:
                proc.wait(timeout=8)
                return
            except subprocess.TimeoutExpired:
                pass
        else:
            import signal

            group = os.getpgid(proc.pid)
            os.killpg(group, signal.SIGTERM)
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(group, 0)  # 探活：组里还有活着的进程
            except OSError:
                return
            # SIGKILL 在所有 POSIX 系统上都有；getattr 只是让这条分支在非 POSIX 上也能被单测覆盖到。
            os.killpg(group, getattr(signal, "SIGKILL", signal.SIGTERM))
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            return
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

    `launcher`：启动前缀命令（如 `xvfb-run -a`）。需要虚拟显示器的环境用它包住浏览器，
    进程生命周期与浏览器一致，不需要额外常驻服务。
    `launch_args`：额外浏览器参数（容器里一般要 `--no-sandbox --headless=new`）。
    两者都只影响"怎么拉起进程"，不影响后面的 CDP 连接方式——换部署形态只改配置。

    `headless=True`（默认）时由这里补上无窗口参数，并**忽略 launcher**：
    有 headless 就不需要虚拟显示器，`xvfb-run` 反而会多起一个进程。
    """

    #: headless 模式下补的参数：无窗口 + 关掉"自动化"指纹 + 固定视口（BOSS 按视口算布局）。
    #: `--disable-blink-features=AutomationControlled` 不会隐藏 UA，
    #: 只是别让页面从 `navigator.webdriver` 一眼看出是脚本——风控里最常见的判定项之一。
    HEADLESS_ARGS = (
        "--headless=new",
        "--window-size=1440,900",
        "--hide-scrollbars",
        "--disable-blink-features=AutomationControlled",
    )

    def __init__(
        self,
        *,
        chrome_path: str = "",
        profile_dir: str = "",
        port: int = 9222,
        start_timeout_s: float = 20.0,
        launch_args: Sequence[str] | None = None,
        launcher: Sequence[str] | None = None,
        headless: bool = False,
        sleep: Callable[[float], None] = time.sleep,
        popen: Callable[[list[str]], Any] = _spawn,
        port_open: Callable[[int], bool] = _port_open,
        close_proc: Callable[[Any], None] = _close_process,
    ) -> None:
        self.chrome_path = chrome_path
        self.profile_dir = profile_dir
        self.port = int(port)
        self.start_timeout_s = float(start_timeout_s)
        self.launch_args = [str(arg) for arg in (launch_args or ())]
        self.launcher = [str(arg) for arg in (launcher or ())]
        self.headless = bool(headless)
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
                # 进程退出后端口还要几百毫秒才释放：等一下再判断，避免每次都误报"仍在监听"。
                closed = False
                deadline = time.monotonic() + CLOSE_WAIT_S
                while self.is_ready():
                    if time.monotonic() >= deadline:
                        logger.warning("采集 Chrome 已发出关闭，但端口 {} 仍在监听，请手动检查", self.port)
                        break
                    self._sleep(0.2)
                else:
                    closed = True
                if closed:
                    # 正常退出时 Chrome 会自己清杂项锁；SIGTERM 收尾不干净时，这里兜底清，
                    # 免得下一次启动被 "profile appears to be in use" 挡住。
                    _remove_lock_files(Path(self.profile_dir).expanduser().resolve())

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
        extra = list(self.launch_args)
        launcher = list(self.launcher)
        if self.headless:
            # 已经显式写了 --headless（旧配置/容器）就不重复加，只补其它无窗口参数。
            if any(arg.startswith("--headless") for arg in extra):
                extra = [*extra, *[arg for arg in self.HEADLESS_ARGS[1:] if arg not in extra]]
            else:
                extra = [*self.HEADLESS_ARGS, *extra]
            if launcher:
                logger.info("headless 模式：忽略 launcher {}", " ".join(launcher))
                launcher = []
        try:
            profile.mkdir(parents=True, exist_ok=True)
            _clear_stale_profile_lock(profile)
            proc = self._popen(
                [
                    *launcher,
                    self.chrome_path,
                    f"--remote-debugging-port={self.port}",
                    f"--user-data-dir={profile}",
                    *extra,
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
                logger.info(
                    "采集 Chrome 已启动 | pid={} | port={} | profile={} | 无窗口={} | 额外参数={}",
                    proc.pid,
                    self.port,
                    profile,
                    self.headless,
                    extra or "无",
                )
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


def _split_args(raw: str) -> list[str]:
    """把配置里的"空格分隔参数"拆成列表（允许用引号包住带空格的路径）。"""
    import shlex

    return shlex.split(raw) if raw.strip() else []


def default_debug_chrome() -> DebugChrome:
    settings = get_settings()
    return DebugChrome(
        chrome_path=settings.collect_browser_chrome_path or _find_chrome(),
        profile_dir=settings.collect_browser_profile_dir,
        port=settings.collect_browser_port,
        start_timeout_s=settings.collect_browser_start_timeout_s,
        launch_args=_split_args(settings.collect_browser_extra_args),
        launcher=_split_args(settings.collect_browser_launcher),
        headless=settings.collect_browser_headless,
    )


def default_daily_quota() -> DailyQuota:
    settings = get_settings()
    return DailyQuota(settings.collect_browser_state_file, limit=settings.collect_browser_daily_cap)


__all__ = [
    "BrowserBusy",
    "CdpClient",
    "CdpEndpoint",
    "CdpError",
    "CdpEvaluationError",
    "CdpTimeout",
    "CdpUnavailable",
    "DailyQuota",
    "DebugChrome",
    "acquire_browser",
    "browser_owner",
    "cookie_for_set",
    "cookies_for_domain",
    "default_daily_quota",
    "default_debug_chrome",
    "discover_endpoint",
    "endpoint_from_url",
    "release_browser",
]
