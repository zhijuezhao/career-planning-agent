"""薪资原文 → 月薪区间（F2 闸门用，零 LLM）。"""

from __future__ import annotations

import re

_MONEY = re.compile(
    r"(?P<lo>\d+(?:\.\d+)?)\s*[-~—]\s*(?P<hi>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>元|k|K|万)?\s*(?:/|每)?\s*(?P<period>天|日|月|年)?"
)


def parse_salary(raw: str | None) -> tuple[int | None, int | None]:
    """`150-300/天 → (3300,6600)`；`8-12K/月 → (8000,12000)`；面议 → (None,None)。"""
    if not raw:
        return None, None
    text = str(raw).strip()
    if not text or "面议" in text:
        return None, None
    match = _MONEY.search(text.replace(" ", ""))
    if not match:
        return None, None
    lo = float(match.group("lo"))
    hi = float(match.group("hi"))
    unit = (match.group("unit") or "").lower()
    period = match.group("period") or "月"
    multiplier = 1.0
    if unit == "k":
        multiplier = 1000.0
    elif unit == "万":
        multiplier = 10000.0
    if period in ("天", "日"):
        multiplier *= 22.0
    elif period == "年":
        multiplier /= 12.0
    low = int(round(lo * multiplier))
    high = int(round(hi * multiplier))
    if low > high:
        low, high = high, low
    return low, high


__all__ = ["parse_salary"]
