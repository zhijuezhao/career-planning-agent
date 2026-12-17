"""真实 PostgreSQL 冒烟：`_fetch_and_stage` 多值 INSERT ... ON CONFLICT DO NOTHING RETURNING。

验证三件事：
1. 一页多行（staged/rejected 混合）一次批量写入，计数 staged/rejected 正确；
2. 页内重复 URL 由 seen 去重，跨次重复 URL 由数据库唯一约束去重并计入 duplicated；
3. 整个测试在事务里执行并回滚，不污染业务库。
"""

from __future__ import annotations

import time

import pytest
from app.core.job_agent.collect.types import CollectTarget, RawJobRow
from app.core.job_agent.tasks.context import TaskContext
from app.core.job_agent.workflows.job_collect import JobCollectWorkflow
from app.domain.models.agent_task import AgentTask
from app.domain.models.collect import CollectStaging
from sqlalchemy import func, select
from tests.conftest import test_session_factory


class _FakeAdapter:
    def __init__(self, rows):
        self._rows = rows

    async def fetch(self, _target):
        return list(self._rows)


def _row(title: str, url: str, description: str | None = None) -> RawJobRow:
    return RawJobRow(
        title=title,
        source_url=url,
        source_domain="www.zhipin.com",
        company="冒烟测试公司",
        city="北京",
        salary=None,
        description=(
            description
            if description is not None
            else "负责公司日常业务处理与数据整理，配合团队完成相关流程优化工作，按时输出报表并跟进异常事项。"
        ),
        requirements="",
    )


@pytest.mark.asyncio
async def test_fetch_and_stage_bulk_insert_against_real_postgres():
    stamp = f"{int(time.time() * 1000)}"
    task_key = f"smoke_batch_insert_{stamp}"
    url_good_1 = f"https://www.zhipin.com/job_detail/smoke-good-1-{stamp}.html"
    url_good_2 = f"https://www.zhipin.com/job_detail/smoke-good-2-{stamp}.html"
    url_bad = f"https://www.zhipin.com/job_detail/smoke-bad-{stamp}.html"

    async with test_session_factory() as session:
        task = AgentTask(task_key=task_key, task_type="job_collect", status="running")
        session.add(task)
        await session.flush()
        task_id = int(task.id)
        target = CollectTarget(task_id=task_id, industry_code="tmp", title="冒烟岗位")

        # 第一页：1 条通过 + 1 条描述过短被拒 + 1 条页内重复 URL
        first_rows = [
            _row("会计", url_good_1),
            _row("运营助理", url_bad, description="太短"),
            _row("会计", url_good_1),
        ]
        counters_1 = {"targets_done": 0, "collected": 0, "staged": 0, "rejected": 0, "duplicated": 0}
        try:
            wf = JobCollectWorkflow(TaskContext(task=task, session=session))
            await wf._fetch_and_stage(_FakeAdapter(first_rows), target, set(), counters_1)

            assert counters_1["collected"] == 3
            assert counters_1["staged"] == 1, "通过闸门的 1 条应 staged"
            assert counters_1["rejected"] == 1, "描述过短的 1 条应 rejected"
            assert counters_1["duplicated"] == 1, "页内重复 URL 应计 duplicated"

            # 第二页（全新 seen）：url_good_1 与库里已有冲突应走 DB 去重，url_good_2 正常入库
            second_rows = [_row("会计", url_good_1), _row("财务专员", url_good_2)]
            counters_2 = {"targets_done": 0, "collected": 0, "staged": 0, "rejected": 0, "duplicated": 0}
            await wf._fetch_and_stage(_FakeAdapter(second_rows), target, set(), counters_2)

            assert counters_2["collected"] == 2
            assert counters_2["staged"] == 1, "只有新 URL 入库"
            assert counters_2["rejected"] == 0
            assert counters_2["duplicated"] == 1, "DB 唯一约束冲突应计 duplicated"

            rows = list(
                (
                    await session.execute(
                        select(CollectStaging)
                        .where(CollectStaging.task_id == task_id)
                        .order_by(CollectStaging.id)
                    )
                ).scalars()
            )
            assert len(rows) == 3
            by_url = {row.source_url: row for row in rows}
            assert by_url[url_good_1].status == "staged"
            assert by_url[url_good_2].status == "staged"
            assert by_url[url_bad].status == "rejected"
            assert by_url[url_bad].reject_code == "desc_too_short"
        finally:
            await session.rollback()

    # 回滚确认：测试数据不留在业务库
    async with test_session_factory() as verify:
        remain = int(
            (
                await verify.execute(
                    select(func.count())
                    .select_from(CollectStaging)
                    .where(CollectStaging.task_id == task_id)
                )
            ).scalar()
            or 0
        )
        assert remain == 0
        task_remain = await verify.get(AgentTask, task_id)
        assert task_remain is None
