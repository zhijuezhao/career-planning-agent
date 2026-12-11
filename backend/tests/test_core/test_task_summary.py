"""任务汇报（S5）：数字先说话 —— 采集几条、入库几条、生成几个画像。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.core.job_agent.tasks.context import TaskContext
from app.core.job_agent.tasks.summary import SummaryService

_T0 = datetime(2026, 12, 10, 9, 2, tzinfo=timezone.utc)


def _task(status="completed", task_type="industry_automation", adapter="boss_browser", error=None, **kw):
    base = dict(
        id=78,
        task_key="k",
        task_type=task_type,
        adapter=adapter,
        status=status,
        error=error,
        started_at=_T0,
        finished_at=_T0 + timedelta(minutes=14, seconds=36),
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _ctx(stats, warnings=None):
    return TaskContext(task=SimpleNamespace(id=78), session=None, stats=stats, warnings=warnings or [])


def _build(task, ctx):
    return asyncio.run(SummaryService.build(task, ctx))


def test_industry_automation_headline_counts():
    ctx = _ctx(
        {
            "adapter": "boss_browser",
            "targets": 1,
            "collected": 15,
            "staged": 15,
            "rejected": 0,
            "pipeline": {"accepted": 15, "rejected": 0, "skipped": 0, "raw_written": 15, "profiles": 3},
            "step_count": 3,
        }
    )
    summary = _build(_task(), ctx)
    assert summary["headline"] == "采集 15 条、入库 15 条、生成 3 个画像（完成）"
    assert "采集源：boss_browser" in summary["bullets"]
    assert "管线：通过 15" in summary["bullets"]
    assert "耗时：14m36s" in summary["bullets"]
    assert summary["metrics"]["elapsed_s"] == 876.0


def test_job_collect_awaiting_review_points_to_approval():
    ctx = _ctx({"adapter": "boss_browser", "targets": 1, "collected": 2, "staged": 2, "rejected": 0, "step_count": 2})
    summary = _build(_task(status="awaiting_review", task_type="job_collect"), ctx)
    assert summary["headline"] == "采集 2 条、2 条进暂存（待审核）"
    assert any("审批暂存样本" in bullet for bullet in summary["bullets"])


def test_rejected_rows_are_visible():
    ctx = _ctx({"collected": 15, "staged": 12, "rejected": 3, "step_count": 2})
    summary = _build(_task(task_type="job_collect"), ctx)
    assert "拒收 3 条" in summary["headline"]


def test_partial_pipeline_stats_do_not_crash():
    """老任务或半途数据：只有部分键也要出人话，不能因为缺键报错。"""
    ctx = _ctx({"collected": 5, "pipeline": {"accepted": 4}, "step_count": 2})
    summary = _build(_task(), ctx)
    assert summary["headline"] == "采集 5 条（完成）"
    assert "管线：通过 4" in summary["bullets"]


def test_failed_task_keeps_error_and_reason():
    ctx = _ctx({"adapter": "boss_browser", "targets": 1, "collected": 0, "step_count": 2})
    summary = _build(_task(status="failed", error="ValueError: 登录状态已失效"), ctx)
    assert "失败" in summary["headline"]
    assert "登录状态已失效" in summary["headline"]
    assert any(bullet.startswith("失败原因：") for bullet in summary["bullets"])


def test_unknown_task_type_falls_back_but_keeps_step_count():
    ctx = _ctx({"step_count": 1})
    summary = _build(_task(task_type="noop"), ctx)
    assert summary["headline"] == "noop 任务完成"
    assert "步骤统计：1 步，警告 0 条" in summary["bullets"]


def test_warnings_are_rendered():
    ctx = _ctx({"collected": 1, "step_count": 1}, warnings=["第 3 条详情页缺少描述"])
    summary = _build(_task(task_type="job_collect"), ctx)
    text = SummaryService.render_text(summary)
    assert "⚠ 第 3 条详情页缺少描述" in text
    assert summary["metrics"]["collected"] == 1


def test_cancelled_task_says_so_instead_of_pretending_finished():
    """取消不是完成：不能出现"采集 15 条（完成）"这种话，也不能承诺数据已入库。"""
    ctx = _ctx({"collected": 6, "staged": 6, "step_count": 2})
    summary = _build(_task(status="cancelled", task_type="job_collect"), ctx)
    assert summary["headline"].startswith("任务已取消")
    assert "完成" not in summary["headline"]
    assert "已采到 6 条" in summary["headline"]
    assert "进行到第 2 步" in summary["headline"]
    assert "不会入库" in summary["headline"]
