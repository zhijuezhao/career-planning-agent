#!/usr/bin/env python
"""给**缺少岗位向量**的 `job_profiles` 补 `job_match_embeddings`（零 LLM，只花 embedding）。

为什么需要这个脚本（2026-10-04 实测事故）
----------------------------------------
学生端"选择岗位"一步提示：

    岗位库还没有可用的岗位向量，或本次匹配没有返回结果……

而库里的真实情况是：`job_profiles` 有 87 条画像、`job_match_embeddings` **0 行**。
根因是**写入方缺失**：`embed_job()` 原先只有两个调用点 ——
管理员手动新建岗位（`admin/jobs.py` 的 `create_job`）和单人重建
（`POST /admin/jobs/{id}/re-embed`）。**B1–B5 的导入链路（persist / 聚合）从不写向量**，
所以"导入了一整张表"并不会让匹配可用。

`aggregate_roles()` 现在会在每组落到 `job_profiles` 后顺手写向量，
所以**新导入**会自动带上；本脚本负责两类存量数据：
1. 该修复之前导入的画像（例如本次那 87 条）；
2. 向量写入时失败/被清掉的画像。

用法::

    # 只补缺失的（默认；已存在且内容一致的会跳过）
    docker exec -e PYTHONPATH=/app/backend -w /app/backend career_backend \
        python scripts/backfill_job_embeddings.py

    # 全部重算（换 embedding 模型/维度后必须这样跑一遍）
    ... python scripts/backfill_job_embeddings.py --all

    # 只看看要处理哪些，不写库
    ... python scripts/backfill_job_embeddings.py --dry-run

退出码：0 = 全部成功；1 = 有失败（逐条原因会打印）。

## ⚠️ 2026-10-24 事故与修复：**必须加载 DB 的模型配置**

现象：用户报"岗位库明明有相关岗位却匹配不上，转而推销售岗"。
排查发现库里的岗位向量与本机查询侧**不在同一个向量空间**（同文本余弦距离 ≈ 1.0）。

根因：本脚本原先**从不调用 `reload_registry()`** → `get_embeddings()` 拿不到 DB 里配置的
embedding 模型（`qwenai/qwen3.7-text-embedding-flash`），回落到 `.env` 的 `EMBEDDING_*`
（另一套模型）。于是**写进去的向量与查询侧不同源**，而且**不会报任何错** ——
距离只是集体变成 ~1.0，表现就是"所有岗位都不匹配"。

修复（两处）：
1. 进入 `backfill()` 先 `reload_registry(session)`，并**打印实际生效的模型**；
2. 写完做一次**空间自检**：抽样把库里的 `content` 用同一个客户端重新 embed，
   与库里的向量比距离；> `SPACE_CHECK_TOLERANCE` 就报错并**以非 0 退出**
   （宁可脚本失败，也不要静默写坏候选集）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.llm.embeddings import clear_embeddings_cache, get_embeddings  # noqa: E402
from app.core.llm.registry import get_registry_snapshot, reload_registry  # noqa: E402
from app.core.matching.job_matcher import build_job_text, embed_job  # noqa: E402
from app.domain.models.job import JobProfile  # noqa: E402
from app.domain.models.vector import JobMatchEmbedding  # noqa: E402
from app.infrastructure.database import async_session_factory  # noqa: E402
from sqlalchemy import select  # noqa: E402

#: 空间自检容差：同一模型对同一文本，余弦距离应≈0（实测 0.000~0.003）
SPACE_CHECK_TOLERANCE = 0.05

#: 自检抽样条数（够发现"整体换模型"，又不会多花 embedding 调用）
SPACE_CHECK_SAMPLE = 3


@dataclass
class BackfillStats:
    total: int = 0
    embedded: int = 0
    skipped_current: int = 0
    failed: list[str] = field(default_factory=list)
    #: 写后空间自检发现的问题（非空 → 退出码 1；见模块 docstring 的 2026-10-24 事故）
    space_problems: list[str] = field(default_factory=list)


async def backfill(all_profiles: bool) -> BackfillStats:
    stats = BackfillStats()
    async with async_session_factory() as session:
        # 🔴 必须先加载 DB 的模型配置（2026-10-24 事故根因）：否则会回落到 env 的
        #    另一套 embedding 模型，写出**跨空间**向量，且不报错。
        await reload_registry(session)
        spec = get_registry_snapshot().embedding if get_registry_snapshot() else None
        if spec is None:
            print("[WARN] DB 未配置 embedding 模型，将回落到 env 的 EMBEDDING_* 配置", file=sys.stderr)
        else:
            print(f"[MODEL] {spec.provider_name}/{spec.model_name} dim={spec.dim} base={spec.base_url}")
        clear_embeddings_cache()

        profiles = (await session.execute(select(JobProfile).order_by(JobProfile.id))).scalars().all()
        existing = {
            row.job_profile_id: row
            for row in (await session.execute(select(JobMatchEmbedding))).scalars().all()
        }

        for profile in profiles:
            stats.total += 1
            text = build_job_text(profile)
            if not text.strip():
                stats.failed.append(f"id={profile.id} {profile.title!r}：岗位文本为空，跳过")
                continue

            row = existing.get(profile.id)
            # 内容没变的不用重算（embedding 是按内容算的，重算纯浪费）
            if row is not None and not all_profiles and row.content == text:
                stats.skipped_current += 1
                continue

            result = await embed_job(profile.id, session=session)
            if result is None:
                stats.failed.append(f"id={profile.id} {profile.title!r}：embed 失败（见后端日志 warning）")
            else:
                stats.embedded += 1

        stats.space_problems = await _space_check(session)

    return stats


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return 1.0 - dot / (na * nb) if na and nb else float("nan")


async def _space_check(session) -> list[str]:
    """写完自检：库里向量必须与「当前客户端重新 embed 同一 content」同空间。

    Returns:
        问题列表（空 = 通过）。
    """
    client = get_embeddings()
    rows = (
        await session.execute(select(JobMatchEmbedding).order_by(JobMatchEmbedding.id).limit(SPACE_CHECK_SAMPLE))
    ).scalars().all()

    problems: list[str] = []
    for row in rows:
        stored = [float(v) for v in row.embedding]
        fresh = [float(v) for v in await client.aembed_query(row.content or "")]
        distance = _cosine(stored, fresh)
        verdict = "OK" if distance <= SPACE_CHECK_TOLERANCE else "空间不一致"
        print(f"[SPACE-CHECK] job={row.job_profile_id} 距离={distance:.6f} -> {verdict}")
        if distance > SPACE_CHECK_TOLERANCE:
            problems.append(
                f"job={row.job_profile_id} 距离={distance:.4f}（> {SPACE_CHECK_TOLERANCE}）："
                "写入侧与查询侧不是同一个 embedding 模型"
            )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="给缺少岗位向量的画像补 job_match_embeddings")
    parser.add_argument("--all", action="store_true", help="全部重算（换向量模型后用）")
    parser.add_argument("--dry-run", action="store_true", help="只列出要处理的画像，不写库")
    args = parser.parse_args(argv)

    if args.dry_run:
        async def _list() -> None:
            async with async_session_factory() as session:
                profiles = (
                    await session.execute(select(JobProfile).order_by(JobProfile.id))
                ).scalars().all()
                existing = {
                    row.job_profile_id: row
                    for row in (await session.execute(select(JobMatchEmbedding))).scalars().all()
                }
                missing = [p for p in profiles if p.id not in existing]
                stale = [
                    p for p in profiles
                    if (row := existing.get(p.id)) is not None and row.content != build_job_text(p)
                ]
                print(f"[dry-run] 画像 {len(profiles)} 条；缺向量 {len(missing)} 条；内容已变需重算 {len(stale)} 条")
                for profile in missing[:20]:
                    print(f"  缺向量 | id={profile.id} | {profile.title} | {profile.level}")
                for profile in stale[:20]:
                    print(f"  内容变 | id={profile.id} | {profile.title} | {profile.level}")

        asyncio.run(_list())
        return 0

    stats = asyncio.run(backfill(args.all))
    print(
        f"[SUMMARY] 画像 {stats.total} 条 → 写入 {stats.embedded} 条、"
        f"已是最新 {stats.skipped_current} 条、失败 {len(stats.failed)} 条"
    )
    for line in stats.failed:
        print(f"[FAIL] {line}", file=sys.stderr)
    for line in stats.space_problems:
        print(f"[SPACE-FAIL] {line}", file=sys.stderr)
    if stats.space_problems:
        print(
            "[SPACE-FAIL] 写入的向量与查询侧不是同一模型 → 匹配会全体失败。"
            "请先确认「系统配置 > 模型」里的 embedding 模型，再带 --all 重跑。",
            file=sys.stderr,
        )
    return 1 if (stats.failed or stats.space_problems) else 0


if __name__ == "__main__":
    raise SystemExit(main())
