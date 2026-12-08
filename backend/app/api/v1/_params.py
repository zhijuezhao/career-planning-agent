"""共享路径参数类型（安全整改 F5）。

Postgres 的 bigint 上界是 2^63-1；裸 `int` 只校验"是整数"，超大值会一路传到
asyncpg 才报 `DataError: value out of int64 range` → 500（靶场 M-3.2）。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Path

#: 路径里的资源 ID：下界 1，上界 2^63-1（Postgres bigint）。
#: 下界取 1 会让 `/resume/-1` 从 404 变 422 —— 有意的行为变更。
IDPath = Annotated[int, Path(ge=1, le=9_223_372_036_854_775_807)]
