"""LLM JSON 输出的小工具：去 markdown 围栏 + 宽松解析（2026-11-17，C 方案）。

为什么提到生产：`ab_test/` 沙箱里的 `parse_json_lenient` 已被 4 轮真实实验验证过；
C 方案的抽取/单维打分会频繁解析模型 JSON，再抄一份到生产必然与沙箱分叉。
这里只迁**逻辑**（沙箱代码仍不进 git）。
"""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE_RE = re.compile(r"^```(?:json)?\s*", re.IGNORECASE)


def strip_json_fences(text: str) -> str:
    """去掉 ```json ... ``` 围栏（模型经常带）。"""
    text = (text or "").strip()
    text = _FENCE_RE.sub("", text)
    return re.sub(r"\s*```$", "", text).strip()


def parse_json_lenient(raw: str) -> dict[str, Any]:
    """宽松解析：去围栏后 `json.loads`，要求顶层是对象。

    Raises:
        json.JSONDecodeError: 不是合法 JSON
        ValueError: 顶层不是对象（数组/字符串等）
    """
    data = json.loads(strip_json_fences(raw))
    if not isinstance(data, dict):
        raise ValueError("LLM 输出顶层不是 JSON 对象")
    return data


__all__ = ["parse_json_lenient", "strip_json_fences"]
