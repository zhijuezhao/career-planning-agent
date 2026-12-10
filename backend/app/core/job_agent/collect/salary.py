"""薪资原文 → 月薪区间（F2 闸门用，零 LLM）。"""

from __future__ import annotations

import re
from typing import Match

_MONEY = re.compile(
    r"(?P<lo>\d+(?:\.\d+)?)\s*[-~—]\s*(?P<hi>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>元|k|K|万)?\s*(?:/|每)?\s*(?P<period>天|日|月|年)?"
)


def _match(raw: str | None) -> Match[str] | None:
    if not raw or "面议" in str(raw):
        return None
    return _MONEY.search(str(raw).strip().replace(" ", ""))


def _unit_multiplier(lo: float, unit: str, period: str) -> float:
    """`unit` 为空表示页面没写单位，按数量级推断：
    月薪 ≥100 按元、<100 按千元（`8000-12000` 与 `8-12` 都落在千元到万元这一档）；
    日结、年薪不带单位时按元（实习日薪通常写作 `150-200/天`，不能套用月薪规则）。
    """
    if unit == "k":
        return 1000.0
    if unit == "万":
        return 10000.0
    if not unit and period not in ("天", "日", "年") and lo < 100:
        return 1000.0
    return 1.0


def parse_salary(raw: str | None) -> tuple[int | None, int | None]:
    """`150-300/天 → (3300,6600)`；`8-12K/月 → (8000,12000)`；面议 → (None,None)。"""
    match = _match(raw)
    if not match:
        return None, None
    lo = float(match.group("lo"))
    hi = float(match.group("hi"))
    unit = (match.group("unit") or "").lower()
    period = match.group("period") or "月"
    multiplier = _unit_multiplier(lo, unit, period)
    if period in ("天", "日"):
        multiplier *= 22.0
    elif period == "年":
        multiplier /= 12.0
    low = int(round(lo * multiplier))
    high = int(round(hi * multiplier))
    if low > high:
        low, high = high, low
    return low, high


def salary_unit_is_inferred(raw: str | None) -> bool:
    """薪资里写了一个区间、但没写单位（金额靠数量级推断）时为 True。"""
    match = _match(raw)
    return match is not None and not match.group("unit")


__all__ = ["parse_salary", "salary_unit_is_inferred"]
