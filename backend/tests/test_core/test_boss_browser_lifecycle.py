"""采集专用 Chrome 的按需启停、当日采集上限、试跑脚本。

全部用假进程/临时文件验证，不启动真实浏览器、不连数据库、不访问真实站点。
每个用例对应一个必须能被证伪的错误实现：
- 端口上已有 Chrome 时也去再启动一个；
- 把不是自己启动的 Chrome 关掉；
- 两个采集任务先后使用时，前一个结束时把浏览器关了导致后一个断掉；
- 启动超时后留下一个孤儿 Chrome 进程；
- 当日上限不计数、跨天不清零、计数文件损坏时崩溃、并发下超发；
- 试跑脚本连接数据库、一次打印超过 10 条、失败时退出码为 0。
"""

from __future__ import annotations

import ast
import importlib.util
import json
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from app.core.job_agent.collect import browser as lifecycle
from app.core.job_agent.collect.types import CollectTarget, RawJobRow, SourceBlocked, SourceUnavailable

# ── 假进程 / 假端口 ───────────────────────────────────────────────────────────


class FakeProc:
    def __init__(self, pid: int, *, exit_code: int | None = None) -> None:
        self.pid = pid
        self.alive = exit_code is None
        self.exit_code = exit_code

    def poll(self) -> int | None:
        return self.exit_code if not self.alive else None

    def wait(self, timeout: float | None = None) -> int:
        if self.alive:
            raise subprocess.TimeoutExpired("fake-chrome", timeout or 0)
        return self.exit_code or 0

    def terminate(self) -> None:
        self.alive = False


class Harness:
    """记录 DebugChrome 对外发生的每个动作；`port_comes_up` 控制启动后端口是否开始监听。"""

    def __init__(
        self,
        *,
        listening: bool = False,
        chrome_exists: bool = True,
        port_comes_up: bool = True,
        exit_code: int | None = None,
    ) -> None:
        self.listening = listening
        self.port_comes_up = port_comes_up
        self.exit_code = exit_code
        self.launches: list[list[str]] = []
        self.procs: list[FakeProc] = []
        self.closes: list[int] = []
        self.sleeps: list[float] = []
        self.chrome_exists = chrome_exists

    def popen(self, args: list[str]) -> FakeProc:
        self.launches.append(args)
        self.procs.append(FakeProc(pid=4242 + len(self.procs), exit_code=self.exit_code))
        return self.procs[-1]

    def port_open(self, port: int) -> bool:
        return self.listening

    def close_proc(self, proc: FakeProc) -> None:
        self.closes.append(proc.pid)
        proc.alive = False
        self.listening = False

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if self.port_comes_up and self.procs and self.procs[-1].alive:
            self.listening = True

    def chrome(self, **overrides: Any) -> lifecycle.DebugChrome:
        base: dict[str, Any] = {
            "chrome_path": r"D:\fake\chrome.exe" if self.chrome_exists else "",
            "profile_dir": r"D:\fake\profile",
            "popen": self.popen,
            "port_open": self.port_open,
            "close_proc": self.close_proc,
            "sleep": self.sleep,
        }
        return lifecycle.DebugChrome(**{**base, **overrides})


# ── Chrome 按需启停 ───────────────────────────────────────────────────────────


def test_open_launches_debug_chrome_with_dedicated_profile() -> None:
    h = Harness()
    chrome = h.chrome(profile_dir=r"D:\fake\collect-profile")

    assert chrome.open() is True

    assert len(h.launches) == 1, "端口上没有调试 Chrome 时必须自己拉起一个"
    args = h.launches[0]
    assert args[0] == r"D:\fake\chrome.exe"
    assert "--remote-debugging-port=9222" in args
    assert "--user-data-dir=" + r"D:\fake\collect-profile" in args, "必须使用采集专用配置目录"
    assert "about:blank" in args, "启动时不主动打开任何网站"


def test_launcher_and_extra_args_wrap_the_browser_command() -> None:
    """部署形态差异只体现在命令行前缀与额外参数上（容器里要 --no-sandbox / headless）。"""
    h = Harness()
    chrome = h.chrome(
        launch_args=["--no-sandbox", "--headless=new"],
        launcher=["xvfb-run", "-a"],
    )

    assert chrome.open() is True

    args = h.launches[0]
    assert args[:2] == ["xvfb-run", "-a"], "启动前缀必须在浏览器路径之前，才能包住浏览器进程"
    assert args[2] == r"D:\fake\chrome.exe"
    assert "--no-sandbox" in args and "--headless=new" in args, "额外参数要原样传给浏览器"
    assert "--remote-debugging-port=9222" in args, "加参数也不能丢掉调试端口"


def test_no_launcher_or_extra_args_by_default() -> None:
    h = Harness()
    h.chrome().open()
    assert h.launches[0][0] == r"D:\fake\chrome.exe", "开发机上第一条就应该是 chrome 本身"
    assert "--no-sandbox" not in h.launches[0], "开发机不需要（也不应该）关掉浏览器沙箱"


def test_headless_mode_adds_no_window_args_and_drops_launcher() -> None:
    """用户要求（2026-12-15）：采集/登录都不能在桌面上弹窗。

    headless=True 时由 DebugChrome 自己补 --headless=new（UA 不再带 HeadlessChrome），
    并忽略 xvfb-run：有 headless 就不需要虚拟显示器，留着只会多起一个进程。
    """
    h = Harness()
    chrome = h.chrome(
        launch_args=["--no-sandbox"],
        launcher=["xvfb-run", "-a"],
        headless=True,
    )

    assert chrome.open() is True

    args = h.launches[0]
    assert args[0] == r"D:\fake\chrome.exe", "headless 时不套 launcher（xvfb 无意义）"
    assert "--headless=new" in args, "无窗口：必须是新 headless（旧 headless 的 UA 会自报家门）"
    assert "--window-size=1440,900" in args, "固定视口，否则风控按 800x600 部署布局"
    assert "--disable-blink-features=AutomationControlled" in args, "去掉最容易被识别的自动化指纹"
    assert "--no-sandbox" in args, "用户自己配的参数不能被吞掉"
    assert args.count("--headless=new") == 1, "已经写过的 headless 参数不要重复加"


def test_headless_can_be_switched_off_for_manual_debugging() -> None:
    h = Harness()
    chrome = h.chrome(launcher=["xvfb-run", "-a"], headless=False)

    assert chrome.open() is True

    assert h.launches[0][:2] == ["xvfb-run", "-a"], "关掉 headless 时 launcher 必须照旧生效"
    assert "--headless=new" not in h.launches[0]


def test_default_debug_chrome_is_headless() -> None:
    """默认值必须是无窗口，否则用户桌面上会冒出 Chrome。"""
    from app.config import Settings

    assert Settings.model_fields["collect_browser_headless"].default is True


def test_default_debug_chrome_reads_the_deployment_config(monkeypatch) -> None:
    from types import SimpleNamespace

    settings = SimpleNamespace(
        collect_browser_chrome_path="/usr/bin/chromium",
        collect_browser_profile_dir="/app/.chrome-profile-linux",
        collect_browser_port=9222,
        collect_browser_start_timeout_s=20.0,
        collect_browser_extra_args="--no-sandbox --disable-dev-shm-usage --headless=new",
        collect_browser_launcher="",
        collect_browser_headless=True,
    )
    monkeypatch.setattr(lifecycle, "get_settings", lambda: settings)

    chrome = lifecycle.default_debug_chrome()

    assert chrome.chrome_path == "/usr/bin/chromium"
    assert chrome.profile_dir == "/app/.chrome-profile-linux"
    assert chrome.launch_args == ["--no-sandbox", "--disable-dev-shm-usage", "--headless=new"]
    assert chrome.launcher == []
    assert chrome.headless is True


def test_argument_split_keeps_a_quoted_path_together() -> None:
    assert lifecycle._split_args('  --user-agent "Mozilla/5.0 (X11; Linux)" ') == [
        "--user-agent",
        "Mozilla/5.0 (X11; Linux)",
    ]
    assert lifecycle._split_args("   ") == []


def test_spawn_puts_the_browser_in_its_own_process_group(monkeypatch) -> None:
    """容器里 Chrome 被 xvfb-run 包着：必须自成进程组，否则关不掉真正的浏览器进程。"""
    recorded: dict[str, Any] = {}

    def fake_popen(args: list[str], **kwargs: Any) -> FakeProc:
        recorded["args"] = args
        recorded["kwargs"] = kwargs
        return FakeProc(pid=1)

    monkeypatch.setattr(lifecycle.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(lifecycle.os, "name", "posix")

    lifecycle._spawn(["/usr/bin/chromium", "about:blank"])

    assert recorded["kwargs"].get("start_new_session") is True


def test_close_process_kills_the_whole_group_when_the_child_outlives_the_wrapper(monkeypatch) -> None:
    import signal

    # Windows 上没有 SIGKILL 常量（那条分支只在 Linux 上跑），代码里回退到 SIGTERM
    sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
    calls: list[tuple[int, int]] = []
    proc = FakeProc(pid=9001)

    def fake_killpg(pgid: int, sig: int) -> None:
        calls.append((pgid, sig))

    monkeypatch.setattr(lifecycle.os, "name", "posix")
    monkeypatch.setattr(lifecycle.os, "getpgid", lambda pid: 9001, raising=False)
    monkeypatch.setattr(lifecycle.os, "killpg", fake_killpg, raising=False)

    lifecycle._close_process(proc)

    assert calls[0] == (9001, signal.SIGTERM), "先礼貌结束整个进程组"
    assert calls[-1] == (9001, sigkill), "包装进程退了但浏览器还在：补 SIGKILL，不留孤儿"


def test_close_process_does_not_sigkill_when_the_group_is_already_gone(monkeypatch) -> None:
    import signal

    calls: list[tuple[int, int]] = []
    proc = FakeProc(pid=9002)

    def fake_killpg(pgid: int, sig: int) -> None:
        if sig == 0:
            raise ProcessLookupError  # 探活失败 = 组里已经没进程了
        calls.append((pgid, sig))

    monkeypatch.setattr(lifecycle.os, "name", "posix")
    monkeypatch.setattr(lifecycle.os, "getpgid", lambda pid: 9002, raising=False)
    monkeypatch.setattr(lifecycle.os, "killpg", fake_killpg, raising=False)

    lifecycle._close_process(proc)

    assert [sig for _pgid, sig in calls] == [signal.SIGTERM], "已经退干净的进程组不该再挨 SIGKILL"


def test_stale_profile_lock_from_another_host_is_cleared(tmp_path) -> None:
    """容器重建后主机名变了，旧锁会让 Chrome 永远拒绝启动（真机复现过）。"""
    profile = tmp_path / "profile"
    profile.mkdir()
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        (profile / name).write_text("旧进程留下的")

    lifecycle._clear_stale_profile_lock(profile, readlink=lambda _p: "cb6eaf02e7f0-777")

    assert not (profile / "SingletonLock").exists(), "别的机器留下的锁必须清掉"
    assert not (profile / "SingletonCookie").exists()


def test_live_profile_lock_on_the_same_host_is_respected(tmp_path) -> None:
    import os
    import socket

    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "SingletonLock").write_text("lock")

    with pytest.raises(SourceUnavailable, match="正被另一个进程使用"):
        lifecycle._clear_stale_profile_lock(profile, readlink=lambda _p: f"{socket.gethostname()}-{os.getpid()}")

    assert (profile / "SingletonLock").exists(), "同机还活着的锁不能动"


def test_profile_without_lock_is_left_alone(tmp_path) -> None:
    profile = tmp_path / "profile"
    profile.mkdir()
    lifecycle._clear_stale_profile_lock(profile)  # 不抛异常即可
    assert list(profile.iterdir()) == []


@pytest.mark.skipif(lifecycle.os.name == "nt", reason="需要符号链接权限，Linux/CI 覆盖")
def test_open_clears_a_stale_lock_before_launching(tmp_path) -> None:
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "SingletonLock").symlink_to("old-container-4242")
    h = Harness()

    assert h.chrome(profile_dir=str(profile)).open() is True

    assert len(h.launches) == 1, "清掉锁之后必须照常启动"
    assert not (profile / "SingletonLock").exists()


def test_open_uses_running_chrome_and_never_closes_it() -> None:
    h = Harness(listening=True)
    chrome = h.chrome()

    assert chrome.open() is True
    chrome.close()

    assert h.launches == [], "已有调试 Chrome 在运行时不得再启动一个"
    assert h.closes == [], "不是自己启动的 Chrome 绝不能关闭"


def test_browser_stays_up_until_the_last_user_releases_it() -> None:
    h = Harness()
    chrome = h.chrome()

    assert chrome.open() and chrome.open()  # 任务 A、任务 B 先后开始使用
    chrome.close()  # 任务 A 结束

    assert h.closes == [], "还有任务在用时不得关闭浏览器"
    assert chrome.is_ready() is True
    chrome.close()  # 任务 B 结束
    assert h.closes == [h.procs[0].pid], "最后一个使用者离开后必须关闭自己启动的浏览器"


def test_reopen_after_close_launches_a_new_process() -> None:
    h = Harness()
    chrome = h.chrome()
    chrome.open()
    chrome.close()
    assert chrome.open() is True
    assert len(h.launches) == 2


def test_launch_timeout_reports_unavailable_and_leaves_no_orphan() -> None:
    h = Harness(port_comes_up=False)

    with pytest.raises(SourceUnavailable, match="Chrome") as caught:
        h.chrome(sleep=lambda _s: None, start_timeout_s=0.2).open()

    assert "9222" in str(caught.value)
    assert h.closes == [h.procs[0].pid], "启动失败的进程必须回收，不能留下孤儿 Chrome"
    assert h.chrome().is_ready() is False


def test_missing_chrome_reports_unavailable_without_launching() -> None:
    h = Harness(chrome_exists=False)

    with pytest.raises(SourceUnavailable, match="Chrome"):
        h.chrome().open()
    assert h.launches == []


def test_close_without_open_is_harmless() -> None:
    h = Harness(listening=True)
    h.chrome().close()
    assert h.closes == [], "没有打开过就不能关闭任何浏览器"


def test_launch_failure_of_the_process_itself_is_reported(tmp_path: Path) -> None:
    def boom(_args: list[str]) -> FakeProc:
        raise OSError("拒绝访问")

    with pytest.raises(SourceUnavailable, match="Chrome"):
        lifecycle.DebugChrome(
            chrome_path=r"D:\fake\chrome.exe",
            profile_dir=str(tmp_path),
            popen=boom,
            port_open=lambda _p: False,
            close_proc=lambda _p: None,
            sleep=lambda _s: None,
        ).open()


def test_profile_dir_is_always_passed_as_an_absolute_path() -> None:
    # 真机实测（Chrome 158）：--user-data-dir 是相对路径时 Chrome 立即退出且退出码为 0，
    # 调试端口永远不会打开。
    h = Harness()
    h.chrome(profile_dir="./.chrome-profile").open()

    profile_args = [arg for arg in h.launches[0] if arg.startswith("--user-data-dir=")]
    assert len(profile_args) == 1
    assert Path(profile_args[0].split("=", 1)[1]).is_absolute()


def test_chrome_exiting_right_away_fails_fast_instead_of_waiting_for_the_timeout() -> None:
    h = Harness(exit_code=0)
    chrome = h.chrome(start_timeout_s=20.0)

    with pytest.raises(SourceUnavailable, match="立即退出") as caught:
        chrome.open()

    assert "0" in str(caught.value), "要带上退出码，方便排查"
    assert h.sleeps == [], "进程已经退出就不能再等"
    assert h.closes == [h.procs[0].pid]


# ── 当日上限 ─────────────────────────────────────────────────────────────────


def _quota(path: Path, limit: int, *, day: str = "2026-12-09") -> lifecycle.DailyQuota:
    return lifecycle.DailyQuota(path, limit=limit, today=lambda: day)


def test_quota_counts_across_instances_and_refuses_at_limit(tmp_path: Path) -> None:
    path = tmp_path / "quota.json"
    first = _quota(path, 3)
    second = _quota(path, 3)

    assert [first.take(), second.take(), first.take()] == [True, True, True]
    assert second.take() is False, "达到上限后必须拒绝"
    assert first.take() is False
    assert first.used() == 3


def test_quota_resets_on_a_new_day(tmp_path: Path) -> None:
    path = tmp_path / "quota.json"
    late = _quota(path, 1)
    assert late.take() is True and late.take() is False
    next_day = _quota(path, 1, day="2026-12-10")
    assert next_day.take() is True, "第二天必须重新计数"
    assert next_day.used() == 1


def test_quota_survives_a_corrupted_counter_file(tmp_path: Path) -> None:
    path = tmp_path / "quota.json"
    path.write_text("{not json", encoding="utf-8")

    quota = _quota(path, 2)

    assert quota.used() == 0
    assert quota.take() is True
    assert json.loads(path.read_text(encoding="utf-8")) == {"date": "2026-12-09", "used": 1}


def test_quota_grants_exactly_limit_under_concurrent_calls(tmp_path: Path) -> None:
    path = tmp_path / "quota.json"
    granted: list[bool] = []
    lock = threading.Lock()
    start = threading.Barrier(20)

    def worker() -> None:
        quota = _quota(path, 7)
        start.wait()
        ok = quota.take()
        with lock:
            granted.append(ok)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sum(granted) == 7, f"并发下发放了 {sum(granted)} 次，超过上限"
    assert json.loads(path.read_text(encoding="utf-8"))["used"] == 7


def test_quota_zero_means_nothing_is_collected_today(tmp_path: Path) -> None:
    assert _quota(tmp_path / "q.json", 0).take() is False


def test_default_quota_and_chrome_come_from_settings(monkeypatch: Any) -> None:
    from app.config import get_settings

    settings = get_settings().model_copy(
        update={
            "collect_browser_daily_cap": 55,
            "collect_browser_chrome_path": r"D:\x\chrome.exe",
            "collect_browser_profile_dir": r"D:\x\profile",
            "collect_browser_port": 9333,
            "collect_browser_state_file": r"D:\x\state.json",
        }
    )
    monkeypatch.setattr(lifecycle, "get_settings", lambda: settings)

    quota = lifecycle.default_daily_quota()
    chrome = lifecycle.default_debug_chrome()

    assert quota.limit == 55
    assert quota.path == Path(r"D:\x\state.json")
    assert (chrome.port, chrome.chrome_path, chrome.profile_dir) == (9333, r"D:\x\chrome.exe", r"D:\x\profile")


def test_tests_never_consume_the_real_daily_quota() -> None:
    # 公共测试配置把额度文件指到临时目录；否则每跑一轮单测就吃掉当天的真实采集额度。
    from app.config import get_settings

    real = Path(get_settings().collect_browser_state_file).resolve()
    used_by_tests = lifecycle.default_daily_quota().path

    assert used_by_tests != real
    assert not used_by_tests.is_relative_to(real.parent), "测试用的额度文件不能落在真实状态目录里"


# ── 试跑脚本 ─────────────────────────────────────────────────────────────────

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "collect_browser_dryrun.py"

ROW = RawJobRow(
    title="前端开发工程师",
    source_url="https://www.zhipin.com/job_detail/x.html",
    source_domain="www.zhipin.com",
    company="示例科技",
    city="广州",
    salary="15-25K",
)


def _row(title: str) -> RawJobRow:
    return RawJobRow(
        title=title,
        source_url=ROW.source_url,
        source_domain=ROW.source_domain,
        company=ROW.company,
        city=ROW.city,
        salary=ROW.salary,
    )


def _load_script():
    spec = importlib.util.spec_from_file_location("collect_browser_dryrun", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeAdapter:
    stop_reason: str | None = None

    def __init__(self, rows: list | None = None, error: Exception | None = None) -> None:
        self.rows, self.error, self.calls = rows or [], error, []

    async def fetch(self, target: CollectTarget) -> list:
        self.calls.append(target)
        if self.error:
            raise self.error
        return self.rows


def test_dryrun_prints_at_most_ten_rows_and_reports_the_real_count(capsys: Any) -> None:
    script = _load_script()
    rows = [_row(f"岗位{i}") for i in range(12)]
    adapter = FakeAdapter(rows=rows)

    code = script.main(["--keyword", "前端", "--city", "广州", "--limit", "12"], adapter=adapter)

    out = capsys.readouterr().out
    assert code == 0
    assert "岗位0" in out and "岗位9" in out
    assert "岗位10" not in out and "岗位11" not in out, "默认只打印前 10 条"
    assert "未写数据库" in out
    assert "共抓到 12 条" in out, "要告诉用户实际抓到多少条"
    target = adapter.calls[0]
    assert (target.title, target.city, target.max_items) == ("前端", "广州", 12)


def test_dryrun_prints_stop_reason_and_returns_nonzero_when_blocked() -> None:
    script = _load_script()
    lines: list[str] = []

    class Stopped(FakeAdapter):
        stop_reason = "已达当日采集上限 3 条"

    assert script.main(["--keyword", "x"], adapter=Stopped([ROW]), out=lines.append) == 0
    assert any("当日采集上限" in line for line in lines), "停止原因必须打印给用户"

    lines.clear()
    code = script.main(
        ["--keyword", "x"], adapter=FakeAdapter(error=SourceBlocked("BOSS 出现验证码")), out=lines.append
    )
    assert code == 1
    assert any("验证码" in line for line in lines)


def test_dryrun_reports_unavailable_without_a_traceback() -> None:
    script = _load_script()
    lines: list[str] = []
    code = script.main(
        ["--keyword", "x"], adapter=FakeAdapter(error=SourceUnavailable("Chrome 启动失败")), out=lines.append
    )
    assert code == 1
    assert any("Chrome 启动失败" in line for line in lines)


def test_dryrun_script_has_no_database_dependency() -> None:
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    offenders = sorted(
        name
        for name in imported
        if name.startswith(("sqlalchemy", "app.infrastructure.database", "app.domain", "app.api"))
    )
    assert offenders == [], f"试跑脚本不得依赖数据库或接口模块：{offenders}"


@pytest.mark.parametrize(
    "args",
    [
        ["--keyword", "x", "--limit", "0"],
        ["--keyword", "x", "--limit", "1000"],
        ["--keyword", "x", "--max-pages", "0"],
        ["--keyword", "x", "--max-pages", "99"],
        ["--keyword", "   "],
    ],
)
def test_dryrun_rejects_unreasonable_arguments(args: list[str]) -> None:
    script = _load_script()
    with pytest.raises(SystemExit):
        script.main(args, adapter=FakeAdapter())


class LoginChrome:
    chrome_path = r"D:\fake\chrome.exe"
    profile_dir = r"D:\fake\collect-profile"

    def __init__(self, *, ready: bool = True) -> None:
        self.ready = ready
        self.opens = self.closes = 0

    def open(self) -> bool:
        self.opens += 1
        if not self.ready:
            raise SourceUnavailable("Chrome 启动失败")
        return True

    def close(self) -> None:
        self.closes += 1


def test_login_mode_opens_the_collect_chrome_and_closes_it_after_enter(monkeypatch: Any) -> None:
    script = _load_script()
    launched: list[list[str]] = []
    monkeypatch.setattr(
        script, "_open_in_collect_chrome", lambda chrome, url: launched.append([chrome.profile_dir, url])
    )
    chrome, lines, prompts = LoginChrome(), [], []

    code = script.main(["--login"], chrome=chrome, out=lines.append, ask=lambda msg: prompts.append(msg) or "")

    assert code == 0
    assert launched == [[r"D:\fake\collect-profile", "https://www.zhipin.com"]], "登录页必须开在采集专用浏览器里"
    assert (chrome.opens, chrome.closes) == (1, 1), "用户按回车后必须关闭浏览器"
    assert prompts and "回车" in prompts[0]


def test_login_mode_never_collects_jobs(monkeypatch: Any) -> None:
    script = _load_script()
    monkeypatch.setattr(script, "_open_in_collect_chrome", lambda chrome, url: None)
    adapter = FakeAdapter(rows=[ROW])

    assert script.main(["--login"], adapter=adapter, chrome=LoginChrome(), out=lambda _l: None, ask=lambda _m: "") == 0
    assert adapter.calls == [], "--login 只负责登录，不得发起采集（否则会白白消耗额度）"


def test_login_mode_reports_a_chrome_that_cannot_start() -> None:
    script = _load_script()
    lines: list[str] = []
    code = script.main(["--login"], chrome=LoginChrome(ready=False), out=lines.append, ask=lambda _m: "")
    assert code == 1
    assert any("Chrome 启动失败" in line for line in lines)

