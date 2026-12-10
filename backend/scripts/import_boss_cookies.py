"""把导出的 BOSS Cookie 灌进**当前机器**的采集 Chrome（S4.3，在容器里跑）。

宿主导出 → 容器导入，是容器里能采集的唯一不需要暴露图形界面的办法：
Linux 版 Chrome 读不懂 Windows 加密过的 profile，但 Cookie 本身可以直接写进去。

用法（容器内，工作目录 /app/backend）：
    docker cp backend/.state/boss_cookies.json career_backend:/app/backend/.state/boss_cookies.json
    docker exec -w /app/backend career_backend python scripts/import_boss_cookies.py

脚本最后会打开一次搜索页做**登录态自检**：被跳回登录页就说明 Cookie 已失效，
需要重新在宿主登录并再导出一次（退出码 3，便于脚本判断）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.job_agent.collect.browser import default_debug_chrome  # noqa: E402
from app.core.job_agent.collect.browser.cdp import (  # noqa: E402
    CdpClient,
    cookies_for_domain,
    discover_endpoint,
)
from app.core.job_agent.collect.browser.cities import NATIONWIDE_CITY_CODE  # noqa: E402
from app.core.job_agent.collect.browser.risk import is_login_page  # noqa: E402
from app.core.job_agent.collect.browser.scripts import JS_EXTRACT_LIST, JS_PAGE_URL, search_url  # noqa: E402
from app.core.job_agent.collect.types import SourceUnavailable  # noqa: E402

DEFAULT_FILE = "./.state/boss_cookies.json"
VERIFY_KEYWORD = "前端开发"
#: 自检结论：3 = Cookie 已失效（被跳回登录页），与 1（环境/文件问题）区分开。
EXIT_LOGIN_EXPIRED = 3
VERIFY_SETTLE_S = 3.0


def out(message: str) -> None:
    print(message, flush=True)


def _load_cookies(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cookies = data.get("cookies") if isinstance(data, dict) else data
    if not isinstance(cookies, list):
        raise ValueError("文件里没有 cookies 列表")
    return cookies_for_domain([c for c in cookies if isinstance(c, dict)])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 BOSS Cookie 导入本机采集 Chrome")
    parser.add_argument("--file", default=DEFAULT_FILE, help=f"Cookie 文件，默认 {DEFAULT_FILE}")
    parser.add_argument("--skip-verify", action="store_true", help="只导入，不做登录态自检")
    args = parser.parse_args(argv)

    source = Path(args.file).expanduser().resolve()
    if not source.is_file():
        out(f"找不到 Cookie 文件：{source}")
        out("请先在开发机运行 scripts/export_boss_cookies.py，再 docker cp 进容器")
        return 1
    try:
        cookies = _load_cookies(source)
    except (OSError, ValueError, TypeError) as exc:
        out(f"Cookie 文件无法解析：{exc}")
        return 1
    if not cookies:
        out("Cookie 文件里没有 zhipin.com 的条目")
        return 1

    chrome = default_debug_chrome()
    try:
        chrome.open()
    except SourceUnavailable as exc:
        out(f"无法启动采集 Chrome：{exc}")
        return 1

    client: CdpClient | None = None
    try:
        endpoint = discover_endpoint(f"127.0.0.1:{chrome.port}")
        if endpoint is None:
            out(f"调试端口 {chrome.port} 上没有 Chrome 调试端点")
            return 1
        client = CdpClient(endpoint.ws_url).open()
        written = client.set_cookies(cookies)
        out(f"写入 {written}/{len(cookies)} 条 BOSS Cookie（{endpoint.browser or '未知版本'}）")
        if written == 0:
            out("一条都没写进去：检查文件内容是否被截断")
            return 1
        if args.skip_verify:
            return 0

        tab = client.new_tab(search_url(VERIFY_KEYWORD, NATIONWIDE_CITY_CODE))
        if not tab:
            out("自检失败：开不了搜索页")
            return 1
        client.wait_for_load(tab, timeout=15)
        time.sleep(VERIFY_SETTLE_S)
        page_url = str(client.evaluate(tab, JS_PAGE_URL) or "")
        items = client.evaluate(tab, JS_EXTRACT_LIST)
        count = len(items) if isinstance(items, list) else 0
        client.close_tab(tab)

        if is_login_page(page_url):
            out("自检：被跳回登录页 → 这份 Cookie 已失效，请重新登录后再导出")
            return EXIT_LOGIN_EXPIRED
        if count == 0:
            out(f"自检：能进搜索页（{page_url}），但列表没有岗位 —— 可能是页面还在加载或关键词无结果")
            return 0
        out(f"自检通过：搜索页读到 {count} 个岗位（{page_url}）")
        return 0
    finally:
        if client is not None:
            client.close()
        chrome.close()


if __name__ == "__main__":
    raise SystemExit(main())
