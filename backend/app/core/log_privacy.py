"""日志脱敏小工具（2026-10-26 审计 G）。

简历解析/补充的材料里含姓名、电话、学校、公司等个人信息；这些内容**不能进日志**。
但排查时又需要"这两行日志说的是不是同一次坏输出" —— 于是用长度 + 内容指纹代替原文：

- 长度：能看出是"被截断"还是"模型返回了空"；
- `sha256` 前 12 位：同一次输出可对齐，不同输出可区分，且**不可逆**。

日志里永远不要出现 `raw` / `content` / `text` 本体。
"""

from __future__ import annotations

import hashlib


def text_fingerprint(text: str | None) -> str:
    """内容指纹（sha256 前 12 位；空值返回 `empty`）。"""
    if not text:
        return "empty"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def log_safe_summary(text: str | None) -> str:
    """日志用摘要：`len=1234 fp=abc123def456`（**不含原文**）。"""
    return f"len={len(text or '')} fp={text_fingerprint(text)}"


__all__ = ["log_safe_summary", "text_fingerprint"]
