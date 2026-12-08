"""日志脱敏（审计 G，2026-10-26）：日志里只能有长度 + 指纹，不能有原文。"""

from __future__ import annotations

from app.core.log_privacy import log_safe_summary, text_fingerprint

_PII_TEXT = '{"basic_info": {"name": "张三", "phone": "13800001111"}}'


def test_summary_has_no_plaintext():
    summary = log_safe_summary(_PII_TEXT)
    assert "张三" not in summary
    assert "13800001111" not in summary
    assert f"len={len(_PII_TEXT)}" in summary
    assert text_fingerprint(_PII_TEXT) in summary


def test_fingerprint_is_stable_and_distinguishes():
    assert text_fingerprint(_PII_TEXT) == text_fingerprint(_PII_TEXT)
    assert text_fingerprint(_PII_TEXT) != text_fingerprint(_PII_TEXT + " ")
    assert len(text_fingerprint(_PII_TEXT)) == 12


def test_empty_values():
    assert text_fingerprint("") == "empty"
    assert text_fingerprint(None) == "empty"
    assert log_safe_summary(None) == "len=0 fp=empty"
