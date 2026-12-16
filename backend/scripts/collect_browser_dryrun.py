"""浏览器采集试跑：真实打开 BOSS 搜索页抓取岗位，只打印到屏幕，不写数据库。

用途：改动采集逻辑后，先肉眼核对抓到的内容对不对，再接入正式流程。
本脚本不建任务、不写 collect_staging、不写岗位画像，也不导入任何数据库模块；
唯一的外部影响是「每打开一个岗位详情页消耗 1 个当日采集额度」。

用法（在 backend 目录下）：
    python scripts/boss_login_qr.py
        推荐：无窗口登录。二维码存成 .state/boss_login.png，手机扫码后自动写入登录态。
    python scripts/collect_browser_dryrun.py --login
        备用：弹出采集专用 Chrome 窗口人工登录（会弹窗，平时别用）。
    python scripts/collect_browser_dryrun.py --keyword 前端 --city 广州 --limit 10
        抓取并在屏幕上打印前 10 条。
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.job_agent.collect.adapters.boss_browser import BossBrowserAdapter  # noqa: E402
from app.core.job_agent.collect.browser import default_debug_chrome  # noqa: E402
from app.core.job_agent.collect.types import CollectTarget, SourceBlocked, SourceUnavailable  # noqa: E402

BOSS_HOME = "https://www.zhipin.com"
DEFAULT_SHOW = 10


def _bounded(low: int, high: int) -> Callable[[str], int]:
    def parse(value: str) -> int:
        number = int(value)
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"必须是 {low} 到 {high} 之间的整数")
        return number

    return parse


def _open_in_collect_chrome(chrome: Any, url: str) -> None:
    """在采集专用 Chrome 里打开网页（配置目录相同，Chrome 会交给已运行的窗口）。"""
    subprocess.Popen(
        [chrome.chrome_path, f"--user-data-dir={chrome.profile_dir}", url],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _login(chrome: Any, out: Callable[[str], None], ask: Callable[[str], str]) -> int:
    try:
        chrome.open()
    except SourceUnavailable as exc:
        out(f"无法打开采集 Chrome：{exc}")
        return 1
    try:
        _open_in_collect_chrome(chrome, BOSS_HOME)
        out("已打开采集专用 Chrome。请在那个窗口里登录 BOSS（建议用小号）。")
        ask("登录完成后回到这里按回车，浏览器会自动关闭…")
    finally:
        chrome.close()
    out("采集 Chrome 已关闭。现在可以运行不带 --login 的试跑命令。")
    return 0


def main(
    argv: list[str] | None = None,
    *,
    adapter: Any = None,
    chrome: Any = None,
    out: Callable[[str], None] = print,
    ask: Callable[[str], str] = input,
) -> int:
    parser = argparse.ArgumentParser(description="BOSS 浏览器采集试跑（不写数据库）")
    parser.add_argument("--keyword", default="前端开发", help="搜索关键词")
    parser.add_argument("--city", default="全国", help="搜索城市，默认全国")
    parser.add_argument("--limit", type=_bounded(1, 50), default=10, help="最多抓取多少条（1-50）")
    parser.add_argument("--max-pages", type=_bounded(1, 5), default=2, help="最多翻几页（1-5）")
    parser.add_argument("--show", type=_bounded(1, 50), default=DEFAULT_SHOW, help="屏幕上最多打印多少条")
    parser.add_argument("--login", action="store_true", help="打开采集专用 Chrome 供登录 BOSS")
    args = parser.parse_args(argv)
    if not args.keyword.strip():
        parser.error("--keyword 不能为空")

    if args.login:
        return _login(chrome or default_debug_chrome(), out, ask)

    target = CollectTarget(
        task_id=0,
        industry_code="dryrun",
        title=args.keyword.strip(),
        city=args.city.strip(),
        max_items=args.limit,
        max_pages=args.max_pages,
    )
    out(f"试跑：关键词「{target.title}」｜城市：{target.city}｜最多 {target.max_items} 条｜最多 {target.max_pages} 页")
    out("只打印到屏幕，未写数据库；每打开一个岗位详情页会消耗 1 个当日采集额度。")
    try:
        active = adapter if adapter is not None else BossBrowserAdapter()
        rows = asyncio.run(active.fetch(target))
    except (SourceBlocked, SourceUnavailable) as exc:
        out(f"采集已停止：{exc}")
        return 1

    shown = min(len(rows), args.show)
    out(f"共抓到 {len(rows)} 条，显示前 {shown} 条：")
    for index, row in enumerate(rows[:shown], start=1):
        parts = [str(value) for value in (row.company, row.city, row.salary) if value]
        out(f"{index}. {row.title}｜{'｜'.join(parts) if parts else '（无公司/城市/薪资）'}")
        out(f"   {row.source_url}")
    if len(rows) > shown:
        out(f"其余 {len(rows) - shown} 条未显示（可用 --show 调整）。")
    stop_reason = getattr(active, "stop_reason", None)
    if stop_reason:
        out(f"停止原因：{stop_reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
