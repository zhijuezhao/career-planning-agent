"""LLM JSON 小工具测试（C 方案 M2，2026-11-17）。"""

from __future__ import annotations

import json

import pytest
from app.core.llm.json_utils import parse_json_lenient, strip_json_fences


@pytest.mark.parametrize(
    "raw",
    [
        '```json\n{"a": 1}\n```',
        '```\n{"a": 1}\n```',
        '  {"a": 1}  ',
    ],
)
def test_parse_plain_and_fenced(raw: str):
    assert parse_json_lenient(raw) == {"a": 1}


def test_strip_only_leading_fence_with_opening_token():
    assert strip_json_fences('```json\n{"a": 1}') == '{"a": 1}'


def test_non_object_raises_value_error():
    with pytest.raises(ValueError, match="对象"):
        parse_json_lenient("[1, 2, 3]")


def test_invalid_json_raises_json_decode_error():
    with pytest.raises(json.JSONDecodeError):
        parse_json_lenient("{not json}")
