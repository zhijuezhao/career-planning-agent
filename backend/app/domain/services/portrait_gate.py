"""画像完整性闸门（Step 13，2026-10-26）。

设计稿：`docs/六维评分量表-十分制-设计稿.md` §6；用户决策：
1. **允许存草稿**（`PUT /profile` 不拦），只在 `POST /profile/snapshot` 拦；
2. 缺证据的维度返回给用户填**内容**（不是让他自评分数）；
3. 「暂时没有」是**枚举回答**（`declared_absent`），不是自由文本；
4. 只挡新增，不迁移存量空快照。

判定口径（唯一真相，接口与闸门共用这一份）
--------------------------------------------
- `scored`：表单里有 1–10 的分数；
- `declared_absent`：用户显式声明"暂时没有"（有效回答，允许入库，但匹配时该维不参与）；
- `missing`：既没分、也没声明 → **需要补充**；
- 六维**全部** missing 且无任何五层内容 → `blank`（这是解析失败/扫描件的信号，
  不能拿去让用户手工填六维，要引导重传简历）。

为什么"缺"和"低分"必须分开
--------------------------
十分制之前，空六维 = `{}`，"没有证据"和"能力为零"在库里长得一样；
匹配把 0 当分数 → 缺维被重罚。现在 `null` 是缺失，0 不合法（量程 1–10）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.dimensions.rubrics import DIMENSION_ORDER, SCALE_MAX, SCALE_MIN

#: 表单里记录"用户声明暂时没有"的键（前端写、后端读）
DECLARED_ABSENT_KEY = "portrait_absent"


def _is_valid_score(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and SCALE_MIN - 1e-9 <= float(value) <= SCALE_MAX + 1e-9
    )


def flat_scores(form_raw: dict | None) -> dict[str, float]:
    """把表单里的六维归一成**扁平** `{维度: 分数}`（只收合法分数）。

    与 `snapshot_service._six_dim_scores` 同一口径，但那边的历史版本不校验量程；
    这里是新口径（1–10），不合法的一律视为"没有"。
    """
    form = form_raw or {}
    out: dict[str, float] = {}
    flat = form.get("six_dim_scores")
    if isinstance(flat, dict):
        for name, value in flat.items():
            if _is_valid_score(value):
                out[str(name)] = round(float(value), 1)
    scoring = form.get("dimension_scoring")
    if isinstance(scoring, dict):
        dims = scoring.get("dimensions")
        if isinstance(dims, dict):
            for name, detail in dims.items():
                if name in out or not isinstance(detail, dict):
                    continue
                value = detail.get("score")
                if _is_valid_score(value):
                    out[str(name)] = round(float(value), 1)
    return out


def declared_absent(form_raw: dict | None) -> list[str]:
    """用户显式声明"暂时没有"的维度（只认已知六维，去重保序）。"""
    raw = (form_raw or {}).get(DECLARED_ABSENT_KEY)
    if not isinstance(raw, list):
        return []
    seen: list[str] = []
    for item in raw:
        name = str(item)
        if name in DIMENSION_ORDER and name not in seen:
            seen.append(name)
    return seen


@dataclass
class PortraitStatus:
    """一次画像完整性判定。"""

    scored: dict[str, float] = field(default_factory=dict)
    declared_absent: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """每个维度要么有分、要么被显式声明"没有"。"""
        return not self.missing

    @property
    def blank(self) -> bool:
        """六维全空**且**没有任何声明 —— 解析失败的典型形态。"""
        return not self.scored and not self.declared_absent

    def to_dict(self) -> dict[str, Any]:
        return {
            "complete": self.complete,
            "blank": self.blank,
            "scored": dict(self.scored),
            "declared_absent": list(self.declared_absent),
            "missing": list(self.missing),
        }


def evaluate(form_raw: dict | None) -> PortraitStatus:
    """判定表单的画像完整度。**纯函数**，不访问数据库，便于单测与复用。"""
    scores = flat_scores(form_raw)
    absent = declared_absent(form_raw)
    missing = [dim for dim in DIMENSION_ORDER if dim not in scores and dim not in absent]
    return PortraitStatus(scored=scores, declared_absent=absent, missing=missing)


def merge_declared_absent(form_raw: dict | None, dims: list[str]) -> dict:
    """把"暂时没有"的声明并进表单（幂等；未知维度忽略）。"""
    form = dict(form_raw or {})
    current = declared_absent(form)
    for dim in dims:
        if dim in DIMENSION_ORDER and dim not in current:
            current.append(dim)
    if current:
        form[DECLARED_ABSENT_KEY] = current
    return form


__all__ = [
    "DECLARED_ABSENT_KEY",
    "PortraitStatus",
    "declared_absent",
    "evaluate",
    "flat_scores",
    "merge_declared_absent",
]
