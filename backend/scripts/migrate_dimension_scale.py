"""六维量程迁移：旧 1–5 → 新 1–10（2026-10-25 Step 12）

设计稿：`docs/六维评分量表-十分制-设计稿.md` §8；评审意见 R1/R2。

为什么不能"一律线性映射"
------------------------
旧库里相当一部分岗位画像是当年 `job_portrait` 超时后的 **兜底默认值**
（`_DEFAULT_PORTRAIT`：六维全 3 + summary 空，见 `scripts/rerun_portrait.py::_looks_default`）。
`new = 2*old - 0.5` 会把"整排 3（可疑）"变成"整排 5.5（像达标）"，
**比空六维更难发现**。所以本脚本先分类：

- `fallback`：六维同分且 summary 为空（或 `portrait_meta.status == "fallback"`）
  → `requirement_intensity` 置 **NULL** + `portrait_meta.status = "fallback"`，
  匹配端会把它当"该岗位没有画像"（走兜底/跳过），而不是拿假分数当真；
- `healthy`：有分且有区分度 → `new = 2*old - 0.5`，保留 `key_skills`，
  `portrait_meta` 记 `{rubric_version, status: "ok"}`；
- `unknown`：形状不合法 → 不动，列进报告等人工看。

用法
----
```bash
# 1) 干跑（默认，不写库）：输出三类占比与建议动作
python -m scripts.migrate_dimension_scale

# 2) 确认后写库（写前自动备份 JSON 到 scripts/_backup/）
python -m scripts.migrate_dimension_scale --apply

# 3) 回滚
python -m scripts.migrate_dimension_scale --restore scripts/_backup/dimscale_20261025_120000.json
```

幂等：`portrait_meta.rubric_version == RUBRIC_VERSION` 的行会被跳过，
所以重复执行 `--apply` 不会二次缩放（二次缩放会把 5.5 变成 10.5，这是最贵的错）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from loguru import logger
from sqlalchemy import select

# 允许 `python scripts/migrate_dimension_scale.py` 与 `python -m scripts....` 两种跑法
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.dimensions.rubrics import (  # noqa: E402
    RUBRIC_VERSION,
    SCALE_MIN,
)
from app.domain.models.job import JobProfile  # noqa: E402
from app.infrastructure.database import async_session_factory  # noqa: E402

BACKUP_DIR = Path(__file__).resolve().parent / "_backup"

#: 旧口径的上界。超出它的分数说明"这条数据可能已经是新口径"（或脏数据）→ 不动，交人看。
OLD_SCALE_MAX = 5.0


def _scores(value: Any) -> list[float]:
    """把 `requirement_intensity` 解析成六个分数（缺项忽略，整数/浮点都认）。"""
    if not isinstance(value, dict):
        return []
    out: list[float] = []
    for detail in value.values():
        if isinstance(detail, dict):
            score = detail.get("score")
        else:
            score = detail
        if isinstance(score, (int, float)) and not isinstance(score, bool):
            out.append(float(score))
    return out


def _is_fallback(profile: JobProfile, scores: list[float]) -> bool:
    """兜底画像判定：优先看 `portrait_meta`，没有元数据时退回"全同分 + summary 空"。"""
    meta = profile.portrait_meta if isinstance(profile.portrait_meta, dict) else {}
    if meta.get("status") == "fallback":
        return True
    if len(scores) >= 2 and len(set(scores)) == 1 and not (profile.summary or "").strip():
        return True
    return False


def _classify(profile: JobProfile) -> str:
    scores = _scores(profile.requirement_intensity)
    if not scores:
        return "unknown"
    if _is_fallback(profile, scores):
        return "fallback"
    # 量程对不上（例如已经是新口径但没打版本）——不动，交给人看
    if min(scores) < SCALE_MIN - 1e-9 or max(scores) > OLD_SCALE_MAX + 1e-9:
        return "unknown"
    return "healthy"


def _rescale(value: Any) -> dict:
    """`new = 2*old - 0.5`；保留每维的其它键（尤其是 key_skills）。"""
    out: dict[str, Any] = {}
    for name, detail in (value or {}).items():
        if isinstance(detail, dict):
            body = dict(detail)
            score = body.get("score")
            if isinstance(score, (int, float)) and not isinstance(score, bool):
                body["score"] = round(float(score) * 2 - 0.5, 1)
            out[name] = body
        elif isinstance(detail, (int, float)) and not isinstance(detail, bool):
            out[name] = round(float(detail) * 2 - 0.5, 1)
        else:
            out[name] = detail
    return out


async def _load(session) -> list[JobProfile]:
    return list((await session.execute(select(JobProfile))).scalars().all())


def _report(rows: list[JobProfile]) -> dict[str, list[int]]:
    buckets: dict[str, list[int]] = {"fallback": [], "healthy": [], "unknown": []}
    for row in rows:
        buckets[_classify(row)].append(row.id)
    return buckets


async def _dry_run() -> int:
    async with async_session_factory() as session:
        rows = await _load(session)
    buckets = _report(rows)
    total = len(rows)
    fallback = len(buckets["fallback"])
    ratio = (fallback / total * 100) if total else 0.0

    print(f"总量：{total} 条岗位画像")
    for key, ids in buckets.items():
        print(f"  {key:<9}{len(ids):>5} 条  {ids[:10]}{' …' if len(ids) > 10 else ''}")
    print(f"\n兜底画像占比：{ratio:.1f}%")

    if total == 0:
        print("没有岗位画像，无需迁移。")
        return 0
    if ratio > 20:
        print(
            "建议：**先重跑这些岗位画像**（`python -m scripts.rerun_portrait`），"
            "而不是把兜底值迁移成 5.5 —— 占比 >20% 时迁移只会制造一批'伪达标'画像。"
        )
    else:
        print(
            "建议：直接 `--apply` —— 兜底行会被置 NULL（不当真），其余行线性迁移；"
            "旧 3 分 → 新 5.5 分（落在两锚点中点，诚实标注旧数据只有 5 档粒度）。"
        )
    print("\n（干跑不写库。确认后加 `--apply`。）")
    return 0


async def _apply() -> int:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = BACKUP_DIR / f"dimscale_{stamp}.json"

    async with async_session_factory() as session:
        rows = await _load(session)
        backup: list[dict] = []
        changed = skipped = fallback_zeroed = 0

        for row in rows:
            meta = row.portrait_meta if isinstance(row.portrait_meta, dict) else {}
            if meta.get("rubric_version") == RUBRIC_VERSION:
                skipped += 1
                continue
            kind = _classify(row)
            if kind == "unknown":
                skipped += 1
                continue

            backup.append(
                {
                    "id": row.id,
                    "title": row.title,
                    "level": row.level,
                    "requirement_intensity": row.requirement_intensity,
                    "summary": row.summary,
                    "portrait_meta": row.portrait_meta,
                }
            )
            new_meta = dict(meta)
            new_meta["rubric_version"] = RUBRIC_VERSION
            if kind == "fallback":
                row.requirement_intensity = None
                new_meta["status"] = "fallback"
                new_meta.setdefault("portrait_error", "迁移时识别为历史兜底默认值")
                fallback_zeroed += 1
            else:
                row.requirement_intensity = _rescale(row.requirement_intensity)
                new_meta["status"] = "ok"
            row.portrait_meta = new_meta
            changed += 1

        backup_path.write_text(
            json.dumps(backup, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
        await session.commit()

    print(f"已迁移 {changed} 条（其中兜底置 NULL {fallback_zeroed} 条），跳过 {skipped} 条")
    print(f"备份：{backup_path}")
    print(f"回滚：python -m scripts.migrate_dimension_scale --restore {backup_path}")
    logger.info("六维量程迁移完成 | changed={} | fallback={}", changed, fallback_zeroed)
    return 0


async def _restore(path: Path) -> int:
    payload = json.loads(path.read_text(encoding="utf-8"))
    async with async_session_factory() as session:
        restored = 0
        for item in payload:
            row = await session.get(JobProfile, item["id"])
            if row is None:
                logger.warning("回滚目标不存在，跳过 | id={}", item["id"])
                continue
            row.requirement_intensity = item["requirement_intensity"]
            row.summary = item["summary"]
            row.portrait_meta = item["portrait_meta"]
            restored += 1
        await session.commit()
    print(f"已从备份回滚 {restored} 条：{path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="六维量程迁移（1–5 → 1–10）")
    parser.add_argument("--apply", action="store_true", help="真正写库（默认只是干跑）")
    parser.add_argument("--restore", type=Path, default=None, help="从备份 JSON 回滚")
    args = parser.parse_args()

    if args.restore is not None:
        return asyncio.run(_restore(args.restore))
    if args.apply:
        return asyncio.run(_apply())
    return asyncio.run(_dry_run())


if __name__ == "__main__":
    raise SystemExit(main())
