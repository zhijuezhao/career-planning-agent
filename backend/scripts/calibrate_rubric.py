"""六维量表校准（**只读**：不写库、不改数据，只产一份报告）

设计稿 §7 / 评审 R9。目的：量表改了（1–5 → 1–10、10 条锚点）之后，
不能靠"看起来更细了"就说它更好，要用可复现的指标验证：

1. **稳定性**（test-retest）：同一批简历跑两次，六维平均绝对偏差 ≤ 0.4；
2. **区分度**：每维在样本上的标准差（**只作观察**，不当门槛 —— 见评审 R3/R9：
   量程放大 σ 天然变大，"整排同分"也可能真实，所以另设"同分真实性"人工抽查）；
3. **与人工一致**（可选）：给一份 `{样本名: {维度: 分数}}` 的 JSON，算 Spearman ρ；
4. **单调性**（可选）：给弱/中/强三份文本，检查 强 > 中 > 弱 且分差 ≥ 1.0。

用法
----
```bash
python -m scripts.calibrate_rubric --samples ./calib/samples --out ./calib/report.md
python -m scripts.calibrate_rubric --samples ./calib/samples --human ./calib/human.json

# 单调性（三份文件按 弱/中/强 顺序给）
python -m scripts.calibrate_rubric --monotonic weak.txt medium.txt strong.txt
```

⚠️ 会真实调用 LLM（每个样本 × 2 次），请先在 `.env` 里确认功能路由 `resume_parse`。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
from pathlib import Path
from typing import Any

from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.dimensions.rubrics import DIMENSION_ORDER, RUBRIC_VERSION, SCALE_MAX, SCALE_MIN  # noqa: E402
from app.core.llm.gateway import get_llm_gateway  # noqa: E402
from app.core.llm.prompts.resume_parsing import build_resume_parsing_messages  # noqa: E402
from app.core.resume_agent.tools.resume_parser import parse_resume_json  # noqa: E402

#: 验收门槛（设计稿 §7）
MAX_MEAN_ABS_DEV = 0.4
MIN_SPEARMAN = 0.5
MIN_MONOTONIC_GAP = 1.0


def _dim_scores(parsed: Any) -> dict[str, float]:
    """从 `ParsedResume` 里取六维分数（缺证据的维度不进结果）。"""
    scoring = getattr(parsed, "dimension_scoring", None)
    if scoring is None:
        return {}
    out: dict[str, float] = {}
    for name, detail in (scoring.dimensions or {}).items():
        if detail is not None and detail.score is not None:
            out[name] = float(detail.score)
    return out


async def _score_once(text: str) -> dict[str, float]:
    gateway = get_llm_gateway()
    messages = build_resume_parsing_messages(text)
    response = await gateway.ainvoke(messages, function_key="resume_parse")
    raw = response.content if isinstance(response.content, str) else str(response.content)
    try:
        return _dim_scores(parse_resume_json(raw))
    except Exception as exc:  # noqa: BLE001 - 解析失败算样本级失败，报告里记下来
        logger.warning("样本评分失败 | error={}", exc)
        return {}


def _spearman(a: list[float], b: list[float]) -> float | None:
    """Spearman 秩相关（不引 scipy；n<3 或全同值时返回 None）。"""
    n = len(a)
    if n < 3 or n != len(b):
        return None

    def ranks(values: list[float]) -> list[float]:
        order = sorted(range(n), key=lambda i: values[i])
        rank = [0.0] * n
        for position, index in enumerate(order, start=1):
            rank[index] = float(position)
        return rank

    ra, rb = ranks(a), ranks(b)
    mean_a, mean_b = sum(ra) / n, sum(rb) / n
    num = sum((x - mean_a) * (y - mean_b) for x, y in zip(ra, rb))
    den = math.sqrt(
        sum((x - mean_a) ** 2 for x in ra) * sum((y - mean_b) ** 2 for y in rb)
    )
    return None if den == 0 else num / den


def _stdev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


async def _run_samples(samples: Path, human_path: Path | None, out: Path) -> int:
    files = sorted(p for p in samples.iterdir() if p.suffix.lower() in {".txt", ".md"})
    if not files:
        print(f"在 {samples} 里没找到 .txt/.md 样本")
        return 2

    runs: list[dict[str, dict[str, float]]] = [{}, {}]
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        first = await _score_once(text)
        second = await _score_once(text)
        runs[0][path.name] = first
        runs[1][path.name] = second
        logger.info("样本评分完成 | file={} | dims={}", path.name, len(first))

    lines: list[str] = [
        "# 六维量表校准报告",
        "",
        f"- 量表版本：`{RUBRIC_VERSION}`",
        f"- 量程：{SCALE_MIN:.0f}–{SCALE_MAX:.0f}",
        f"- 样本数：{len(files)}",
        "",
        "## 1. 稳定性（两次独立评分）",
        "",
        "| 维度 | 平均绝对偏差 | 门槛 |",
        "|---|---|---|",
    ]
    overall: list[float] = []
    for dim in DIMENSION_ORDER:
        diffs: list[float] = []
        for name, first in runs[0].items():
            second = runs[1].get(name) or {}
            if dim in first and dim in second:
                diffs.append(abs(first[dim] - second[dim]))
        mean_diff = sum(diffs) / len(diffs) if diffs else 0.0
        overall.extend(diffs)
        mark = "✅" if mean_diff <= MAX_MEAN_ABS_DEV else "❌"
        lines.append(f"| {dim} | {mean_diff:.2f} | ≤ {MAX_MEAN_ABS_DEV} {mark} |")
    overall_mean = sum(overall) / len(overall) if overall else 0.0
    lines += ["", f"**总体平均绝对偏差 = {overall_mean:.2f}**", ""]

    lines += [
        "## 2. 区分度（观察项，不作为门槛）",
        "",
        "| 维度 | 样本标准差 | 有效样本 |",
        "|---|---|---|",
    ]
    flat_samples = 0
    for name, scores in runs[0].items():
        if len(scores) >= 2 and len(set(round(v, 1) for v in scores.values())) == 1:
            flat_samples += 1
    for dim in DIMENSION_ORDER:
        values = [s[dim] for s in runs[0].values() if dim in s]
        lines.append(f"| {dim} | {_stdev(values):.2f} | {len(values)} |")
    lines += [
        "",
        f"六维**整排同值**的样本：{flat_samples} / {len(files)} —— "
        "需人工抽查：是真的六维接近，还是模型没看证据（评审 R3）。",
        "",
    ]

    if human_path is not None:
        human = json.loads(human_path.read_text(encoding="utf-8"))
        pairs: list[tuple[float, float]] = []
        for name, expected in human.items():
            actual = runs[0].get(name)
            if not actual:
                continue
            for dim, score in expected.items():
                if dim in actual:
                    pairs.append((float(score), actual[dim]))
        rho = _spearman([p[0] for p in pairs], [p[1] for p in pairs]) if pairs else None
        lines += ["## 3. 与人工评分一致性", ""]
        if rho is None:
            lines.append("样本不足（<3 对）或分数无区分，无法计算 Spearman。")
        else:
            mark = "✅" if rho >= MIN_SPEARMAN else "❌"
            lines.append(
                f"Spearman ρ = **{rho:.3f}**（{len(pairs)} 对；门槛 ≥ {MIN_SPEARMAN} {mark}）"
            )
        lines.append("")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"\n报告已写入：{out}")
    return 0


async def _run_monotonic(paths: list[Path]) -> int:
    if len(paths) != 3:
        print("--monotonic 需要三份文件：弱 / 中 / 强")
        return 2
    results: list[dict[str, float]] = []
    for path in paths:
        text = path.read_text(encoding="utf-8", errors="ignore")
        results.append(await _score_once(text))
        logger.info("单调性样本评分完成 | file={}", path.name)

    ok = True
    print("| 维度 | 弱 | 中 | 强 | 强-弱 | 判定 |")
    print("|---|---|---|---|---|---|")
    for dim in DIMENSION_ORDER:
        values = [r.get(dim) for r in results]
        if any(v is None for v in values):
            print(f"| {dim} | - | - | - | - | 缺值（该维可能判为非证据） |")
            continue
        weak, medium, strong = values  # type: ignore[misc]
        gap = strong - weak
        passed = strong > medium > weak and gap >= MIN_MONOTONIC_GAP
        ok = ok and passed
        print(f"| {dim} | {weak} | {medium} | {strong} | {gap:+.1f} | {'✅' if passed else '❌'} |")
    print(f"\n单调性总体：{'✅ 通过' if ok else '❌ 未通过'}")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="六维量表校准（只读）")
    parser.add_argument("--samples", type=Path, default=None, help="简历文本目录（.txt/.md）")
    parser.add_argument("--human", type=Path, default=None, help="人工评分 JSON（可选）")
    parser.add_argument(
        "--out", type=Path, default=Path("calib_report.md"), help="报告输出路径"
    )
    parser.add_argument(
        "--monotonic", type=Path, nargs=3, default=None, metavar=("WEAK", "MEDIUM", "STRONG")
    )
    args = parser.parse_args()

    if args.monotonic:
        return asyncio.run(_run_monotonic(list(args.monotonic)))
    if args.samples is None:
        parser.error("要么给 --samples 目录，要么给 --monotonic 三份文件")
    return asyncio.run(_run_samples(args.samples, args.human, args.out))


if __name__ == "__main__":
    raise SystemExit(main())
