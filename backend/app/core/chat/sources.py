"""引用溯源（``sources``）载荷的契约与构造 —— #21（2026-10-22）。

## 它回答什么问题

"这条回答凭什么这么说？" —— 每条助手消息可以带一组**结构化依据**，落库到
``chat_messages.sources``（JSONB 数组），前端/管理端可展示"来源"。

与 ``viz`` 的既有约定保持一致：

- 一条消息可以有**多个** source（数组）；没有依据时为 ``NULL``（老数据也是 ``NULL``，
  **不是错误**，读的时候按空数组处理即可）；
- 一律是**纯数据**（可 JSON 序列化、可直接落库），不含 ORM 对象；
- 前端遇到不认识的 ``kind`` 就跳过（与 SSE 兼容策略一致）。

## 目前支持的 kind

| kind | 含义 | 字段 |
|---|---|---|
| ``job`` | 引用了具体岗位画像 | ``id`` / ``title`` |
| ``snapshot`` | 引用了某次画像快照 | ``id``（快照 PK）/ 可选 ``version`` |
| ``tool`` | 这条回答实际调用过的工具（说不清具体行时至少能说清"用了什么"） | ``name`` |
| ``aggregate`` | 基于全库的聚合结论（如岗位大类分布） | ``total`` |

> **只记真的发生过的事**：``tool`` 来自真实的 ``on_tool_end`` 事件；
> ``job`` 来自工作流真的查出来的行。刻意不做"猜来源"，否则溯源比不溯源更危险。
"""

from __future__ import annotations

from typing import Any

#: 一条消息最多保留多少条来源（防止把整张表塞进 JSONB）
MAX_SOURCES = 50


def job_source(job_id: int, title: str | None = None) -> dict[str, Any]:
    """引用了一条具体岗位画像。"""
    source: dict[str, Any] = {"kind": "job", "id": int(job_id)}
    if title:
        source["title"] = title
    return source


def snapshot_source(snapshot_id: int | None = None, *, version: int | None = None) -> dict[str, Any]:
    """引用了一次画像快照。

    ``ProfileSnapshot`` 没有自增"版本号"，只有主键 ``id`` 与 ``serial_no``（UUID），
    所以以 ``id`` 为主标识；``version`` 留给未来真有序号时使用（可选）。
    """
    source: dict[str, Any] = {"kind": "snapshot"}
    if snapshot_id is not None:
        source["id"] = int(snapshot_id)
    if version is not None:
        source["version"] = int(version)
    return source


def tool_source(name: str) -> dict[str, Any]:
    """这条回答实际调用过的工具。"""
    return {"kind": "tool", "name": str(name)}


def aggregate_source(total: int) -> dict[str, Any]:
    """基于全库的聚合结论（总量）。"""
    return {"kind": "aggregate", "total": int(total)}


def normalise_sources(items: Any) -> list[dict[str, Any]] | None:
    """把来源列表收敛成可落库的形状：去空、去重、截断。

    - 非 list → ``None``（没有溯源信息，不是错误）；
    - 元素不是 dict / 没有 ``kind`` → 丢弃（宁缺勿脏）；
    - 同一 ``kind``+主键重复 → 只留第一次出现的（保持顺序，便于阅读）；
    - 超过 ``MAX_SOURCES`` → 截断。

    Returns:
        ``None``（无来源）或 ``list[dict]``。
    """
    if not isinstance(items, list):
        return None

    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if not isinstance(kind, str) or not kind:
            continue
        # 去重键：kind + 该 kind 的主标识（job→id / tool→name / snapshot→version）
        identity = str(item.get("id") or item.get("name") or item.get("version") or item.get("total") or "")
        key = (kind, identity)
        if key in seen:
            continue
        seen.add(key)
        result.append(dict(item))
        if len(result) >= MAX_SOURCES:
            break

    return result or None


__all__ = [
    "MAX_SOURCES",
    "aggregate_source",
    "job_source",
    "normalise_sources",
    "snapshot_source",
    "tool_source",
]
