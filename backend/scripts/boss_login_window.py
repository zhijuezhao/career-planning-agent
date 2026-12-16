"""在**宿主机桌面**弹出 BOSS 登录窗口，登录成功后把 Cookie 导出给采集用。

为什么是"宿主机"：容器里的采集 Chrome 跑在 Xvfb 虚拟屏上，桌面看不到窗口
（见 `app/core/job_agent/collect/browser/login.py` 开头的分工说明）。

做什么：
    1. 用**独立的登录配置目录**（默认 `<仓库>/.chrome-profile-boss-login`）启动真 Chrome，
       窗口直接出现在你桌面上，打开 BOSS 登录页；
    2. 你扫码或输密码登录（脚本不碰你的账号密码，也不模拟输入）；
    3. 检测到登录 Cookie（`zp_token` / `geek_zp_token`）后，把 zhipin.com 的 Cookie
       导出到 `backend/.state/boss_cookies.json`（容器每次采集前会自动注入）；
    4. 关闭窗口，并把状态写进 `backend/.state/boss_login_state.json`，管理端能读到。

登录态能活多久：BOSS 的登录 Cookie 是会话级的，浏览器一退就丢，所以每次采集都靠这个
JSON 文件续上；配置文件目录同时保留着，下次登录不用再输账号的概率更高。

用法（仓库根目录，宿主机 Python）：
    python backend/scripts/boss_login_window.py
    python backend/scripts/boss_login_window.py --keep-open --timeout 900

安全边界：导出的文件等于账号凭证，只写本地（权限 600），不打印、不上传。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.core.job_agent.collect.browser.cdp import (  # noqa: E402
    CdpClient,
    cookies_for_domain,
    discover_endpoint,
)
from app.core.job_agent.collect.browser.login import (  # noqa: E402
    LOGIN_COOKIE_HINTS,
    safe_boss_url,
    state_file,
)
from app.core.job_agent.collect.browser.risk import (  # noqa: E402
    LOGIN_PAGE_PATTERN,
    normalize_risk,
)
from app.core.job_agent.collect.browser.scripts import JS_DETECT_RISK  # noqa: E402

BOSS_HOME = "https://www.zhipin.com"
LOGIN_URL = f"{BOSS_HOME}/web/user/?ka=header-login"
#: 弹窗的三种用途：登录 / 过验证码（含安全验证）/ 看账号异常。
WINDOW_REASONS = ("login", "captcha", "account_risk")
DEFAULT_PROFILE = REPO_ROOT / ".chrome-profile-boss-login"
DEFAULT_PORT = 9333
DEFAULT_COOKIE_FILE = REPO_ROOT / "backend" / ".state" / "boss_cookies.json"


def out(message: str) -> None:
    print(message, flush=True)


def find_chrome() -> str:
    if os.name == "nt":
        for root in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(root)
            if not base:
                continue
            path = Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if path.is_file():
                return str(path)
        return ""
    import shutil

    return shutil.which("google-chrome") or shutil.which("chromium") or ""


def write_state(state: str, message: str, **extra: Any) -> None:
    """状态标记：管理端/登录桥都读它，避免"窗口开着但界面说没有登录"。"""
    path = state_file()
    payload = {
        "state": state,
        "message": message,
        "started_at": extra.pop("started_at", None) or time.strftime("%Y-%m-%d %H:%M:%S"),
        "started_ts": extra.pop("started_ts", None) or time.time(),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        **extra,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        out(f"（状态文件写入失败，不影响登录）{exc}")


def logged_in(cookies: list[dict[str, Any]]) -> bool:
    names = {str(item.get("name") or "") for item in cookies}
    return any(hint in names for hint in LOGIN_COOKIE_HINTS)


def page_target_id(targets: list[dict[str, Any]]) -> str | None:
    """从 `Target.getTargets` 的结果里挑一个 page 的 targetId。

    键名是 **`targetId`**，不是 `id`：写成 `pages[0]["id"]` 会 KeyError，
    表现是"窗口弹出来又立刻关掉"（真机踩坑，登录从来没真正走完）。
    """
    for target in targets or []:
        if not isinstance(target, dict) or target.get("type") != "page":
            continue
        target_id = target.get("targetId") or target.get("id")
        if target_id:
            return str(target_id)
    return None


def left_login_page(client: CdpClient, tab: str) -> bool:
    try:
        url = client.evaluate(tab, "location.href")
    except Exception:  # noqa: BLE001 - 页面在跳转，下一轮再看
        return False
    return bool(url) and not LOGIN_PAGE_PATTERN.match(str(url))


def resolve_target_url(url: str | None) -> str:
    """窗口要打开的地址：给了合规的 BOSS 地址就直接打开，否则回落到登录页。

    验证码/账号异常场景会把采集撞墙时的那个地址传进来，让用户在同一个页面上处理；
    只认 zhipin.com（`safe_boss_url` 校验），防止借这个窗口打开任意网站。
    """
    return safe_boss_url(url) or LOGIN_URL


def risk_cleared(client: CdpClient, tab: str) -> bool:
    """窗口里的页面是否已经不再报风险（验证码过了 / 账号恢复正常）。"""
    try:
        raw = client.evaluate(tab, JS_DETECT_RISK)
    except Exception:  # noqa: BLE001 - 页面正在跳转/刷新，下一轮再看
        return False
    return normalize_risk(raw) is None


#: 三种用途各自的提示话术（状态文件 / 终端输出共用）。
WAITING_MESSAGES = {
    "login": "登录窗口已弹出，请在 Chrome 里完成登录",
    "captcha": "验证窗口已弹出，请在 Chrome 里完成验证码/安全验证",
    "account_risk": "账号异常窗口已弹出，请在 Chrome 里查看并处理账号状态",
}
START_MESSAGES = {
    "captcha": "窗口已打开出问题的 BOSS 页面：请在页面上完成验证码/安全验证，通过后会自动继续。",
    "account_risk": "窗口已打开 BOSS：请查看并处理账号异常/受限提示，页面恢复正常后会自动继续。",
}
DONE_MESSAGES = {
    "captcha": "验证已通过",
    "account_risk": "账号问题已处理",
}
TIMEOUT_MESSAGES = {
    "login": "等待登录超时，窗口已关闭，请重新点「登录 BOSS」",
    "captcha": "等待你完成验证超时，窗口已关闭，请重新跑采集任务",
    "account_risk": "等待你处理账号异常超时，窗口已关闭，请重新跑采集任务",
}


#: 在 BOSS 首页点「登录」，把登录框/扫码页弹出来。
#: 现在 `/web/user/?ka=header-login` 会被直接重定向回首页（2026-12 实测），
#: 所以只能先到首页再点按钮；点不到就交给用户自己点。
JS_OPEN_LOGIN = r"""
(() => {
  // 先按结构找（头部登录按钮/登录链接），找不到再按文案兜底。
  const struct = [
    '[class*="header-login"] a', '[class*="header-login"]', '.header-login',
    'a[href*="/web/user"]', '.login-btn', '[class*="btn-login"]',
  ];
  for (const sel of struct) {
    let nodes = [];
    try { nodes = Array.from(document.querySelectorAll(sel)); } catch (e) { continue; }
    const target = nodes.find((e) => (e.getClientRects ? e.getClientRects().length > 0 : true));
    if (target) { target.click(); return 'clicked:' + sel; }
  }
  const nodes = [...document.querySelectorAll('a,button,span,div')];
  const target = nodes.find((e) => {
    const t = (e.innerText || '').trim();
    return t === '登录' || t === '登录/注册' || t === '立即登录' || t === '请登录';
  });
  if (!target) return 'none';
  target.click();
  return 'clicked:' + (target.innerText || '').trim();
})()
"""

#: 登录框有没有真的出来（扫码图/登录表单/密码输入框，任意一个可见即可）。
JS_LOGIN_FORM_OPEN = r"""
(() => {
  const visible = (el) => {
    if (!el) return false;
    if (el.getClientRects && el.getClientRects().length === 0) return false;
    const style = window.getComputedStyle ? window.getComputedStyle(el) : null;
    return !style || (style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0');
  };
  const sels = [
    '.qr-img-box', '.qrcode', '.qr-code', '.login-qrcode', '.scan-code', 'canvas',
    'img[src*="qr"]', '.login-form', '.sign-form', '.sign-in-container',
    'input[type="password"]', '.boss-login-dialog', '.login-register-dialog',
    '.login-dialog', '.login-box', '.boss-login', '.dialog-wrap .sign-form',
  ];
  return sels.some((s) => {
    try { return Array.from(document.querySelectorAll(s)).some(visible); } catch (e) { return false; }
  });
})()
"""


def open_login_form(client: CdpClient, tab: str, *, attempts: int = 3) -> bool:
    """把登录框弹出来；成功返回 True（失败就让人自己点，不硬来）。"""
    for i in range(max(1, attempts)):
        try:
            if client.evaluate(tab, JS_LOGIN_FORM_OPEN) is True:
                return True
            client.evaluate(tab, JS_OPEN_LOGIN)
        except Exception as exc:  # noqa: BLE001 - 页面还在加载/跳转
            out(f"打开登录框失败（第 {i + 1} 次）：{exc}")
        time.sleep(2.5)
    try:
        return client.evaluate(tab, JS_LOGIN_FORM_OPEN) is True
    except Exception:  # noqa: BLE001
        return False


def export_cookies(cookies: list[dict[str, Any]], target: Path) -> int:
    payload = {
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "domain": "zhipin.com",
        "cookies": cookies_for_domain(cookies),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return len(payload["cookies"])


def launch_chrome(chrome_path: str, profile: Path, port: int, start_url: str = LOGIN_URL) -> subprocess.Popen:
    profile.mkdir(parents=True, exist_ok=True)
    # 上次异常退出留下的锁会让 Chrome 认为"另一个电脑在用这个目录"，直接删掉杂项锁。
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        try:
            (profile / name).unlink()
        except OSError:
            pass
    args = [
        chrome_path,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-blink-features=AutomationControlled",
        "--window-size=1280,900",
        "--lang=zh-CN",
        start_url,
    ]
    out(f"启动登录窗口：{chrome_path}（端口 {port}，配置目录 {profile}）")
    if os.name == "nt":
        return subprocess.Popen(args)
    return subprocess.Popen(args, start_new_session=True)


def wait_endpoint(port: int, timeout: float = 20.0) -> str | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        endpoint = discover_endpoint(f"127.0.0.1:{port}")
        if endpoint is not None:
            return endpoint.ws_url
        time.sleep(0.4)
    return None


def close_chrome(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=10, check=False
            )
        else:
            proc.terminate()
    except Exception:  # noqa: BLE001 - 关窗口失败不影响已导出的登录态
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="弹窗登录 BOSS，并把登录态导出给采集")
    parser.add_argument("--profile", default=str(DEFAULT_PROFILE), help="登录专用配置目录")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="调试端口（默认 9333）")
    parser.add_argument("--cookie-file", default=str(DEFAULT_COOKIE_FILE), help="登录态导出路径")
    parser.add_argument("--timeout", type=int, default=600, help="等你处理的最长秒数，默认 600")
    parser.add_argument("--keep-open", action="store_true", help="处理成功后不关窗口")
    parser.add_argument("--chrome", default="", help="chrome 可执行文件路径（默认自动找）")
    parser.add_argument(
        "--reason",
        default="login",
        choices=list(WINDOW_REASONS),
        help="弹窗用途：login=登录 / captcha=过验证码 / account_risk=账号异常",
    )
    parser.add_argument("--url", default="", help="要直接打开的 BOSS 地址（仅 zhipin.com）")
    args = parser.parse_args(argv)

    # 配置里的路径都是相对 `backend/` 写的（容器里 cwd 就是 /app/backend）；
    # 宿主机从仓库根目录启动时必须切过去，否则登录态会写到仓库根的 .state/ 里，
    # 容器那边读不到（真机踩坑：导出了但采集还是说没登录）。
    os.chdir(REPO_ROOT / "backend")

    chrome_path = args.chrome or find_chrome()
    if not chrome_path:
        write_state("error", "没找到 Chrome，请用 --chrome 指定路径", finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        out("没找到 Chrome：请用 --chrome 指定 chrome.exe 的完整路径")
        return 1

    reason = args.reason if args.reason in WINDOW_REASONS else "login"
    target_url = resolve_target_url(args.url)
    cookie_path = Path(args.cookie_file).expanduser().resolve()
    proc = launch_chrome(chrome_path, Path(args.profile).expanduser().resolve(), args.port, target_url)
    write_state(
        "waiting",
        WAITING_MESSAGES[reason],
        pid=proc.pid,
        port=args.port,
        reason=reason,
        url=target_url,
    )
    ws_url = wait_endpoint(args.port)
    if ws_url is None:
        write_state("error", "Chrome 起来了但调试端口没就绪", pid=proc.pid)
        out("Chrome 起来了，但调试端口没就绪，关闭窗口")
        close_chrome(proc)
        return 1

    client: CdpClient | None = None
    try:
        client = CdpClient(ws_url).open()
        pages = [t for t in client.list_targets() if t.get("type") == "page"]
        tab = page_target_id(pages) or client.new_tab(target_url)
        if tab is None:
            out("打不开 BOSS 页面")
            return 1
        client.navigate(tab, target_url)
        client.wait_for_load(tab, timeout=20)
        if reason == "login":
            # 2026-12 实测：未登录时 BOSS 会把 /web/user/?ka=header-login 直接重定向回首页，
            # 所以"停在登录页"这个前提根本成立不了，"离开登录页"更不能当登录成功的信号
            # （真机踩坑：窗口 8 秒后自己判定"登录成功"、导出 16 条没有 zp_token 的 Cookie，采集继续报没登录）。
            # 现在的做法：先把人送到首页，再点「登录」把登录框弹出来；是否登录只认 Cookie。
            if not left_login_page(client, tab):
                out("窗口已打开 BOSS 登录页：请扫码或用账号登录（脚本不会碰你的密码）。")
            elif open_login_form(client, tab):
                out("窗口已打开 BOSS，登录框已弹出：扫码或用账号密码登录（脚本不会碰你的密码）。")
            else:
                out("窗口已打开 BOSS：请在窗口里点右上角「登录」完成登录（脚本不会碰你的密码）。")
        else:
            out(START_MESSAGES[reason])

        deadline = time.monotonic() + max(60, args.timeout)
        last_hint = 0.0
        cookies: list[dict[str, Any]] = []
        clean_streak = 0
        while time.monotonic() < deadline:
            time.sleep(3)
            try:
                cookies = client.cookies(urls=[BOSS_HOME + "/"])
            except Exception as exc:  # noqa: BLE001 - 读失败就再试，别打断等待
                out(f"读取状态失败（继续等）：{exc}")
                continue
            if reason == "login":
                # 只认登录 Cookie（zp_token 等）。"页面离开登录页"不算数，见上面那段注释。
                if logged_in(cookies):
                    break
            else:
                # 验证码 / 账号异常：页面连续两次不再报风险才算处理完
                # （只认一次可能撞上页面还在加载时的"空页暂态"）。
                if risk_cleared(client, tab):
                    clean_streak += 1
                    if clean_streak >= 2:
                        break
                else:
                    clean_streak = 0
            if time.monotonic() - last_hint > 45:
                last_hint = time.monotonic()
                out(f"还没检测到处理完成（剩余 {int(deadline - time.monotonic())}s）…")
        else:
            write_state("error", TIMEOUT_MESSAGES[reason], pid=proc.pid, reason=reason)
            out(TIMEOUT_MESSAGES[reason])
            return 1

        if reason == "login" and not logged_in(cookies):
            write_state("error", "读到 Cookie 但没有登录凭证，请重新登录", pid=proc.pid)
            out("读到 Cookie 但没有登录凭证（缺 zp_token），不导出，避免假的『已登录』。")
            return 1

        count = export_cookies(cookies, cookie_path)
        if count == 0:
            write_state("error", "没读到 Cookie，请重试", pid=proc.pid)
            out("没读到 Cookie，导出失败")
            return 1
        if reason == "login":
            write_state("logged_in", f"登录成功，已导出 {count} 条 Cookie", pid=proc.pid, cookies=count)
            out(f"登录成功：已导出 {count} 条 Cookie → {cookie_path}")
        else:
            write_state(
                "verified",
                f"{DONE_MESSAGES[reason]}，已导出 {count} 条 Cookie",
                pid=proc.pid,
                cookies=count,
                reason=reason,
            )
            out(f"{DONE_MESSAGES[reason]}：已导出 {count} 条 Cookie → {cookie_path}")
        out("这个文件等于账号凭证：不要提交 git、不要发给别人。下次采集会自动注入。")
        return 0
    finally:
        if client is not None:
            client.close()
        if not args.keep_open:
            close_chrome(proc)
            out("登录窗口已关闭。")


if __name__ == "__main__":
    raise SystemExit(main())
