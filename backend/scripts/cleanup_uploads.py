"""清理 `uploads/` 里**没有被任何简历引用**且已过期的文件（2026-10-26 审计 I / P03）。

背景
----
`save_upload_file()` 每次上传都落一个新文件；但下面几种情况会让文件变成孤儿：

- 解析失败/超时后用户重传（旧文件留着）；
- 同一份简历重复上传走了 `content_hash` 复用（新文件其实没进 `resumes`）；
- 用户删除简历（如果将来支持）只删行不删文件。

不做清理的话磁盘会**慢性增长**（10MB 上限 × 每次上传），而且没人会注意到。

口径
----
- 只删**未被 `resumes.file_path` 引用**的文件，且 `mtime` 早于 `--days`（默认 30 天）；
- 只扫 `uploads/user_*/`（简历上传）；`uploads/import/` 是导入原始表格，**永不删**
  （`data_import_jobs` 只记 `file_name`、没记路径，删了无法追溯来源）；
- 被引用的文件**永不删除**，哪怕很旧（用户可能还要看/重解析）；
- 默认**干跑**，只打印将删多少；加 `--apply` 才真删。

用法
----
```bash
python -m scripts.cleanup_uploads                # 干跑
python -m scripts.cleanup_uploads --days 30 --apply
```
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

from loguru import logger

# 允许 `python scripts/cleanup_uploads.py` 与 `python -m scripts.cleanup_uploads` 两种跑法
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings  # noqa: E402


def _resolve(path: str | Path) -> Path:
    return Path(path).resolve()


def find_orphan_files(
    root: Path,
    referenced: set[Path],
    older_than_days: int,
    now: float | None = None,
    subdir_glob: str = "user_*",
) -> list[Path]:
    """返回可删文件列表（**纯函数**，便于单测）。

    只扫 `user_*` 子目录（`save_upload_file` 的产物）。**不碰** `uploads/import/`：
    导入的原始表格在 `data_import_jobs` 里只记了 `file_name`、没有路径 ——
    删了就再也对不上"这批岗位是从哪个文件导的"，那是审计证据而不是垃圾。
    """
    if older_than_days < 0:
        raise ValueError("older_than_days 不能为负")
    cutoff = (now if now is not None else time.time()) - older_than_days * 86400
    orphans: list[Path] = []
    if not root.exists():
        return orphans
    for directory in sorted(root.glob(subdir_glob)):
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            if path.resolve() in referenced:
                continue
            try:
                if path.stat().st_mtime <= cutoff:
                    orphans.append(path)
            except OSError:  # 文件刚被删/无权限 → 跳过，不影响其它文件
                continue
    return orphans


async def _referenced_paths() -> set[Path]:
    from app.domain.models.resume import Resume
    from app.infrastructure.database import async_session_factory
    from sqlalchemy import select

    async with async_session_factory() as session:
        rows = (await session.execute(select(Resume.file_path))).scalars().all()
    return {_resolve(p) for p in rows if p}


def prune_empty_user_dirs(root: Path) -> int:
    """删掉清空后的 `user_*` 目录（只删空的；返回删了几个）。"""
    removed = 0
    if not root.exists():
        return removed
    for directory in sorted(root.glob("user_*")):
        if not directory.is_dir():
            continue
        try:
            directory.rmdir()  # 非空会抛 OSError，天然保护
            removed += 1
        except OSError:
            continue
    return removed


async def _run(days: int, apply: bool) -> int:
    settings = get_settings()
    root = Path(settings.upload_dir)
    referenced = await _referenced_paths()
    orphans = find_orphan_files(root, referenced, days)

    total = sum(p.stat().st_size for p in orphans)
    logger.info(
        "上传目录清理 | root={} | 引用={} | 待删={} | 合计={:.1f}MB | apply={}",
        root,
        len(referenced),
        len(orphans),
        total / 1024 / 1024,
        apply,
    )
    for path in orphans:
        logger.info("  - {}", path)
        if apply:
            try:
                path.unlink()
            except OSError as exc:  # 单个文件删不掉不该中断整批
                logger.warning("  删除失败：{} | {}", path, exc)
    if apply:
        pruned = prune_empty_user_dirs(root)
        if pruned:
            logger.info("  顺手删掉空用户目录：{} 个", pruned)
    return len(orphans)


def main() -> None:
    parser = argparse.ArgumentParser(description="清理缺少引用的上传文件")
    parser.add_argument("--days", type=int, default=30, help="只删 mtime 早于 N 天的文件（默认 30）")
    parser.add_argument("--apply", action="store_true", help="真的删除（默认干跑）")
    args = parser.parse_args()
    asyncio.run(_run(args.days, args.apply))


if __name__ == "__main__":
    main()
