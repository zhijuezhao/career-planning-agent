"""引用溯源载荷（``app/core/chat/sources.py``）单测 —— #21。

守住三件事：
1. 构造出来的形状能直接落 JSONB（纯数据、键名稳定）；
2. ``normalise_sources`` 去空/去重/截断，**绝不因为脏输入抛异常**；
3. 没有来源时返回 ``None``（而不是 ``[]``）—— 与 ``viz`` 的 NULL 语义保持一致。
"""

from __future__ import annotations

import pytest
from app.core.chat.sources import (
    MAX_SOURCES,
    aggregate_source,
    job_source,
    normalise_sources,
    snapshot_source,
    tool_source,
)


class TestConstructors:
    def test_job_source(self):
        assert job_source(12, "前端开发") == {"kind": "job", "id": 12, "title": "前端开发"}

    def test_job_source_without_title(self):
        assert job_source(12) == {"kind": "job", "id": 12}

    def test_job_source_coerces_id_to_int(self):
        assert job_source("12")["id"] == 12

    def test_tool_source(self):
        assert tool_source("job_search") == {"kind": "tool", "name": "job_search"}

    def test_snapshot_source(self):
        """快照没有自增版本号 → 以主键 id 为主标识（version 可选）。"""
        assert snapshot_source(3) == {"kind": "snapshot", "id": 3}
        assert snapshot_source(3, version=7) == {"kind": "snapshot", "id": 3, "version": 7}
        assert snapshot_source(None) == {"kind": "snapshot"}

    def test_aggregate_source(self):
        assert aggregate_source(87) == {"kind": "aggregate", "total": 87}


class TestNormaliseSources:
    @pytest.mark.parametrize("value", [None, [], "oops", 42, {"kind": "job"}])
    def test_non_list_or_empty_becomes_none(self, value):
        assert normalise_sources(value) is None

    def test_keeps_order_and_drops_junk(self):
        items = [
            job_source(1, "A"),
            "junk",  # 非 dict
            {"no_kind": True},  # 缺 kind
            {"kind": ""},  # 空 kind
            tool_source("job_search"),
        ]
        assert normalise_sources(items) == [
            {"kind": "job", "id": 1, "title": "A"},
            {"kind": "tool", "name": "job_search"},
        ]

    def test_deduplicates_same_job_but_keeps_different_kinds(self):
        items = [job_source(1, "A"), job_source(1, "A"), tool_source("job_search"), tool_source("job_search")]
        result = normalise_sources(items)
        assert result == [
            {"kind": "job", "id": 1, "title": "A"},
            {"kind": "tool", "name": "job_search"},
        ]

    def test_same_identity_across_kinds_is_kept(self):
        """`job.id=1` 与 `snapshot.id=1` 是不同的东西，不能被误去重。"""
        result = normalise_sources([job_source(1), snapshot_source(1)])
        assert result == [{"kind": "job", "id": 1}, {"kind": "snapshot", "id": 1}]

    def test_truncates_to_max_sources(self):
        items = [job_source(i) for i in range(1, MAX_SOURCES + 20)]
        assert len(normalise_sources(items)) == MAX_SOURCES

    def test_input_is_not_mutated(self):
        original = [job_source(1)]
        snapshot = [dict(item) for item in original]
        normalise_sources(original)
        assert original == snapshot
