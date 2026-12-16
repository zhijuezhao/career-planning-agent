"""无窗口登录 BOSS（二维码版）：不弹浏览器窗口，只把二维码存成图片给你扫。

为什么这么做（2026-12-15 用户要求）：
- 采集 Chrome 默认 headless（无窗口），但登录必须有人扫一次码；
- `collect_browser_dryrun.py --login` 会弹出一个可见窗口，桌面上很吵，而且窗口本身
  更容易被风控盯上；
- 这里改成：**无窗口打开登录页 → 把二维码截成 PNG → 你用手机扫 → 自动导出 Cookie**。

用法（在 backend 目录下，容器内也一样）：
    python scripts/boss_login_qr.py
        二维码写到 .state/boss_login.png（容器里会出现在宿主 backend/.state/ 下），
        扫完自动把登录态写进 .state/boss_cookies.json，下次采集直接注入。

    python scripts/boss_login_qr.py --timeout 300 --out .state/qr.png

安全边界：导出的 Cookie 等同于账号凭证，只写本地文件（权限 600），不打印、不上传。
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402
from app.core.job_agent.collect.browser import default_debug_chrome  # noqa: E402
from app.core.job_agent.collect.browser.cdp import (  # noqa: E402
    CdpClient,
    cookies_for_domain,
    discover_endpoint,
)
from app.core.job_agent.collect.browser.risk import LOGIN_PAGE_PATTERN  # noqa: E402
from app.core.job_agent.collect.types import SourceUnavailable  # noqa: E402

BOSS_HOME = "https://www.zhipin.com"
#: BOSS 的登录页（未登录时搜索页也会跳到这里）。
LOGIN_URL = f"{BOSS_HOME}/web/user/?ka=header-login"
DEFAULT_QR = "./.state/boss_login.png"

#: 登录成功后 BOSS 一定会种上的 Cookie（任一条出现就算登录了）。
#: 注意 `wt2` / `bst` 是设备标识，未登录也有——拿它们判断会误报"登录成功"（踩过）。
LOGIN_COOKIE_HINTS = ("zp_token", "geek_zp_token")

#: 找二维码元素的外接矩形：BOSS 的登录码是 canvas，也有 img 版本。
JS_QR_RECT = """
(() => {
  const sels = ['.qrcode img', '.qrcode canvas', 'canvas.qrcode', '.code-login canvas',
                '.code-login img', '#qrcode img', '.login-qrcode img', 'canvas', '.qrcode'];
  for (const sel of sels) {
    const el = document.querySelector(sel);
    if (!el) continue;
    const r = el.getBoundingClientRect();
    if (r.width >= 80 && r.height >= 80) {
      return JSON.stringify({x: Math.round(r.x), y: Math.round(r.y),
                             w: Math.round(r.width), h: Math.round(r.height)});
    }
  }
  return '';
})()
"""


def out(message: str) -> None:
    print(message, flush=True)


def _logged_in(cookies: list[dict[str, Any]]) -> bool:
    names = {str(item.get("name") or "") for item in cookies}
    return any(hint in names for hint in LOGIN_COOKIE_HINTS)


def _left_login_page(client: CdpClient, tab: str) -> bool:
    """扫码成功后 BOSS 会把页面从 /web/user/ 跳走；留在登录页就是还没登录。"""
    try:
        url = client.evaluate(tab, "location.href")
    except Exception:  # noqa: BLE001 - 页面还在跳转，下一轮再看
        return False
    return bool(url) and not LOGIN_PAGE_PATTERN.match(str(url))


def _export_cookies(cookies: list[dict[str, Any]], cookie_path: Path) -> int:
    payload = {
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "domain": "zhipin.com",
        "cookies": cookies_for_domain(cookies),
    }
    cookie_path.parent.mkdir(parents=True, exist_ok=True)
    cookie_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(cookie_path, 0o600)
    except OSError:
        pass
    return len(payload["cookies"])


def _save_screenshot(client: CdpClient, tab: str, target: Path) -> tuple[int, int]:
    """截二维码区域（找不到元素就整页截），返回图片宽高，仅用于提示。"""
    rect_raw = client.evaluate(tab, JS_QR_RECT)
    clip = None
    try:
        rect = json.loads(rect_raw) if isinstance(rect_raw, str) and rect_raw else None
    except ValueError:
        rect = None
    if isinstance(rect, dict):
        pad = 12
        clip = {
            "x": max(0, int(rect["x"]) - pad),
            "y": max(0, int(rect["y"]) - pad),
            "width": int(rect["w"]) + pad * 2,
            "height": int(rect["h"]) + pad * 2,
            "scale": 2,
        }
    params: dict[str, Any] = {"format": "png"}
    if clip:
        params["clip"] = clip
    shot = client.call("Page.captureScreenshot", params, session_id=client.attach(tab), timeout=20)
    data = shot.get("data")
    if not isinstance(data, str) or not data:
        raise SourceUnavailable("截图失败：Chrome 没有返回图片数据")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(base64.b64decode(data))
    return (clip["width"], clip["height"]) if clip else (0, 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="无窗口登录 BOSS：二维码存成图片，扫完自动导出 Cookie")
    parser.add_argument("--out", default=DEFAULT_QR, help=f"二维码图片路径，默认 {DEFAULT_QR}")
    parser.add_argument("--timeout", type=int, default=240, help="等扫码的最长秒数，默认 240")
    parser.add_argument("--interval", type=int, default=3, help="检查登录状态的间隔秒数，默认 3")
    args = parser.parse_args(argv)

    settings = get_settings()
    qr_path = Path(args.out).expanduser().resolve()
    cookie_path = Path(settings.collect_browser_cookie_file).expanduser().resolve()

    chrome = default_debug_chrome()
    out(f"启动采集浏览器（无窗口={chrome.headless}，端口 {chrome.port}）…")
    try:
        chrome.open()
    except SourceUnavailable as exc:
        out(f"无法启动采集浏览器：{exc}")
        return 1
    client: CdpClient | None = None
    tab: str | None = None
    try:
        endpoint = discover_endpoint(f"127.0.0.1:{chrome.port}")
        if endpoint is None:
            out(f"调试端口 {chrome.port} 上没有 Chrome 端点")
            return 1
        client = CdpClient(endpoint.ws_url).open()
        tab = client.new_tab(LOGIN_URL)
        if not tab:
            out("打不开 BOSS 登录页")
            return 1
        client.wait_for_load(tab, timeout=20)
        time.sleep(3)  # 二维码是前端渲染的，给一点时间铺出来
        cookies = client.cookies(urls=[BOSS_HOME + "/"])
        if _logged_in(cookies) or _left_login_page(client, tab):
            # 采集配置目录里已经有登录态：不截图、不折腾，直接把 Cookie 刷新到文件即可。
            count = _export_cookies(cookies, cookie_path)
            out(f"已经登录着（沿用现有登录态），无需扫码；已刷新 {count} 条 Cookie → {cookie_path}")
            return 0

        qr = Path(str(qr_path))
        width, height = _save_screenshot(client, tab, qr)
        out(f"二维码已保存：{qr}" + (f"（{width}×{height}）" if width else "（整页截图：没定位到二维码元素）"))
        out("打开这张图，用手机 BOSS 扫码登录。扫完这里会自动继续，不用按键。")

        deadline = time.monotonic() + max(30, args.timeout)
        last_hint = 0.0
        cookies = []
        while time.monotonic() < deadline:
            time.sleep(max(1, args.interval))
            try:
                cookies = client.cookies(urls=[BOSS_HOME + "/"])
            except Exception as exc:  # noqa: BLE001 - 读 Cookie 失败就再试，别把等待中断
                out(f"读取登录状态失败（继续等）：{exc}")
                continue
            if _logged_in(cookies) or _left_login_page(client, tab):
                break
            if time.monotonic() - last_hint > 30:
                last_hint = time.monotonic()
                left = int(deadline - time.monotonic())
                out(f"还没扫到（剩余 {left}s）…二维码过期就重新运行本脚本")
        else:
            out("等待超时：没检测到登录。重新运行本脚本拿新二维码（BOSS 的码几分钟就失效）。")
            return 1

        count = _export_cookies(cookies, cookie_path)
        out(f"登录成功：已导出 {count} 条 Cookie → {cookie_path}")
        out("这个文件等于账号凭证：不要提交 git、不要发给别人。下次采集会自动注入。")
        return 0
    finally:
        if client is not None:
            if tab:
                client.close_tab(tab)
            client.close()
        chrome.close()


if __name__ == "__main__":
    raise SystemExit(main())
