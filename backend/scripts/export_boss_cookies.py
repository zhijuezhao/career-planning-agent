"""导出宿主采集 Chrome 里已登录的 BOSS Cookie（S4.3，在**开发机**上跑）。

为什么需要这一步：容器里的 Chrome 是 Linux 版，Cookie 用另一套加密方式，
宿主 Windows 的 `.chrome-profile` 复制进去也解不开。所以登录态只能"搬 Cookie"：
在宿主登录一次 → 导出 Cookie → 容器里导回去。这样容器不需要暴露图形界面，
也不需要临时 VNC 端口。

前置：先用 `python scripts/collect_browser_dryrun.py --login` 在采集专用 Chrome 里登录 BOSS。

用法（在 backend 目录下）：
    python scripts/export_boss_cookies.py
        默认写到 .state/boss_cookies.json（已在 .gitignore 里，且权限 600）

注意：这个文件等同于"账号密码"，不要提交、不要发给别人、不要贴到聊天里。
"""

from __future__ import annotations

import argparse
import json
import os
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
from app.core.job_agent.collect.types import SourceUnavailable  # noqa: E402

BOSS_HOME = "https://www.zhipin.com"
DEFAULT_OUT = "./.state/boss_cookies.json"


def out(message: str) -> None:
    print(message, flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出采集 Chrome 里的 BOSS 登录 Cookie")
    parser.add_argument("--out", default=DEFAULT_OUT, help=f"输出文件，默认 {DEFAULT_OUT}")
    args = parser.parse_args(argv)

    chrome = default_debug_chrome()
    try:
        chrome.open()
    except SourceUnavailable as exc:
        out(f"无法打开采集 Chrome：{exc}")
        return 1
    client: CdpClient | None = None
    try:
        endpoint = discover_endpoint(f"127.0.0.1:{chrome.port}")
        if endpoint is None:
            out(f"调试端口 {chrome.port} 上没有 Chrome 调试端点，无法导出")
            return 1
        client = CdpClient(endpoint.ws_url).open()
        cookies = cookies_for_domain(client.cookies(urls=[BOSS_HOME + "/"]))
    finally:
        if client is not None:
            client.close()
        chrome.close()

    if not cookies:
        out("没有读到 BOSS 的 Cookie：说明这个采集 Chrome 里还没登录。")
        out("请先运行：python scripts/collect_browser_dryrun.py --login")
        return 1

    payload = {
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "domain": "zhipin.com",
        "cookies": cookies,
    }
    target = Path(args.out).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    # 等同于登录凭证：只允许自己读写。
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass  # Windows 上 chmod 语义有限，忽略即可

    key_names = sorted({str(c.get("name")) for c in cookies})
    out(f"已导出 {len(cookies)} 条 BOSS Cookie → {target}")
    out(f"包含字段：{', '.join(key_names[:12])}{' …' if len(key_names) > 12 else ''}")
    out("这个文件等同于账号凭证：不要提交 git、不要发给别人。")
    out("下一步：docker cp 到容器后运行 scripts/import_boss_cookies.py（见文档）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
