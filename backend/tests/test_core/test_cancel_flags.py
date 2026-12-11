"""取消标记与浏览器单飞（S5.1）：纯逻辑，不连库、不连浏览器。

每个用例对应一次真机事故：
- 只改数据库状态 → 线程继续跑完并写库（取消标记必须能让关键节点抛错）；
- 取消后仍能开新步骤 → 时间线上出现"取消之后还完成了 3 步"；
- 两个任务共用一个浏览器 → 页面互相抢占，后一个任务失败。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from app.core.job_agent.collect.browser import (
    BrowserBusy,
    acquire_browser,
    browser_owner,
    release_browser,
)
from app.core.job_agent.tasks.cancel_flags import (
    TaskCancelled,
    clear_cancel,
    ensure_running,
    is_cancelled,
    request_cancel,
)
from app.core.job_agent.tasks.context import TaskContext


def test_cancel_flag_lifecycle() -> None:
    task_id = 7001
    assert not is_cancelled(task_id)
    request_cancel(task_id)
    assert is_cancelled(task_id)
    clear_cancel(task_id)
    assert not is_cancelled(task_id), "任务收尾后必须清标记，避免 id 复用时误伤"


def test_none_task_id_is_never_cancelled() -> None:
    assert not is_cancelled(None)
    ensure_running(None)  # 不抛


def test_ensure_running_explains_where_it_stopped() -> None:
    task_id = 7002
    request_cancel(task_id)
    try:
        with pytest.raises(TaskCancelled, match="第 2 页开始前"):
            ensure_running(task_id, "第 2 页开始前")
    finally:
        clear_cancel(task_id)


def test_cancelled_task_cannot_open_a_new_step() -> None:
    task_id = 7003
    request_cancel(task_id)
    ctx = TaskContext(task=SimpleNamespace(id=task_id), session=None)
    try:
        with pytest.raises(TaskCancelled):
            async def _run():
                async with ctx.step("fetch_and_stage", "抓取与暂存"):
                    pass

            import asyncio

            asyncio.run(_run())
    finally:
        clear_cancel(task_id)


def test_browser_lock_is_reentrant_for_same_task_and_exclusive_across_tasks() -> None:
    first, second = 7101, 7102
    acquire_browser(first)
    acquire_browser(first)  # 同一任务重复占用（适配器 + 工作流两层）不报错
    try:
        with pytest.raises(BrowserBusy, match=f"任务 #{first}"):
            acquire_browser(second)
        assert browser_owner() == first
    finally:
        release_browser(first)
        release_browser(first)
    assert browser_owner() is None

    acquire_browser(second)
    try:
        assert browser_owner() == second
    finally:
        release_browser(second)
    assert browser_owner() is None


def test_release_by_non_owner_does_not_steal_the_lock() -> None:
    owner, other = 7201, 7202
    acquire_browser(owner)
    try:
        release_browser(other)
        assert browser_owner() == owner, "别人不能把正在用的浏览器'释放'掉"
    finally:
        release_browser(owner)
