"""性能回归：批量查询/写入的 SQL 次数不随任务数/岗位数增长。

对应 2026-12-17 第二轮优化：
- `job_tree_service._load_profile_counts`：全表拉回 → 按本行业过滤 + SQL GROUP BY；
- `collect_service.close_review_if_done`：每个任务 4 条 SQL → 整批固定 3 条。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.domain.services import collect_service
from app.domain.services.job_tree_service import _load_profile_counts


class _FakeResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)

    def scalars(self):
        return iter([row[0] if isinstance(row, tuple) else row for row in self._rows])


class _RecordSession:
    def __init__(self, results):
        self._results = list(results)
        self.queries: list[str] = []
        self.flushes = 0

    async def execute(self, stmt):
        self.queries.append(str(stmt))
        return self._results.pop(0)

    async def flush(self):
        self.flushes += 1


def test_job_tree_counts_is_one_filtered_group_by_query():
    families = [
        SimpleNamespace(id=1, title_key="web前端", aliases=["Web前端开发"]),
        SimpleNamespace(id=2, title_key="前端开发", aliases=[], level=1),
    ]
    session = _RecordSession(
        [
            _FakeResult(
                [
                    (1, "web前端", "specialty", 2),
                    (None, "web前端开发", "specialty", 1),
                    (2, "前端开发", "category", 1),
                ]
            )
        ]
    )

    by_family, by_key, category_families = asyncio.run(_load_profile_counts(session, families))

    assert len(session.queries) == 1
    sql = session.queries[0].upper()
    assert "GROUP BY" in sql and "WHERE" in sql
    assert by_family == {1: 2}
    assert by_key == {"web前端": 2, "web前端开发": 1}
    assert category_families == {2}


def test_close_review_if_done_uses_constant_three_queries():
    task_ids = set(range(1, 11))
    tasks = [
        SimpleNamespace(
            id=tid,
            status="awaiting_review",
            progress=40,
            stats={},
            summary_json={"headline": "采集（待审核）", "bullets": ["审批暂存样本"], "actions": ["去审批"]},
            summary_text="",
        )
        for tid in sorted(task_ids)
    ]
    session = _RecordSession(
        [
            _FakeResult([]),  # 没有 staged 剩余
            _FakeResult(tasks),  # 批量取任务
            _FakeResult([(tid, "accepted", 2) for tid in sorted(task_ids)]),  # 审核统计
        ]
    )

    closed = asyncio.run(collect_service.close_review_if_done(session, task_ids))

    assert closed == sorted(task_ids)
    assert len(session.queries) == 3, "查询数应与任务数无关，固定 3 条"
    assert session.flushes == 1
    first = tasks[0]
    assert first.status == "completed"
    assert first.progress == 100
    assert first.stats["review"] == {"accepted": 2}
    assert "审核完成：通过 2 条、拒绝 0 条" in first.summary_text


def test_close_review_if_done_skips_tasks_with_staged_rows():
    tasks = [
        SimpleNamespace(
            id=2,
            status="awaiting_review",
            progress=40,
            stats={},
            summary_json={},
            summary_text="",
        )
    ]
    session = _RecordSession(
        [
            _FakeResult([(1,)]),  # 任务 1 还有待审样本
            _FakeResult(tasks),
            _FakeResult([]),
        ]
    )

    closed = asyncio.run(collect_service.close_review_if_done(session, {1, 2}))

    assert closed == [2]
    assert len(session.queries) == 3
