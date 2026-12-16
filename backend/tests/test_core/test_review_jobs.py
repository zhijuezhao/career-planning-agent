"""审批入库后台作业（`review_jobs`）。

真机事故背景：同步跑入库要 290~350 秒，浏览器 30 秒超时后用户又点了几次，
同一批数据被并发跑多遍，`/health` 都被拖到 65 秒。这里的测试锁住三件事：
立刻返回 job、单飞不重复入库、失败有话说。
"""

from __future__ import annotations

import asyncio

import pytest
from app.domain.services import review_jobs


class _FakeSession:
    committed = False

    async def commit(self) -> None:
        _FakeSession.committed = True


class _FakeFactory:
    def __call__(self) -> "_FakeFactory":
        return self

    async def __aenter__(self) -> _FakeSession:
        return _FakeSession()

    async def __aexit__(self, *exc: object) -> bool:
        return False


@pytest.fixture(autouse=True)
def _clean_jobs(monkeypatch):
    review_jobs.reset_for_tests()
    monkeypatch.setattr(review_jobs, "async_session_factory", _FakeFactory())
    yield
    review_jobs.reset_for_tests()


async def _wait_done(job_id: str, *, tries: int = 100) -> review_jobs.ReviewJob:
    for _ in range(tries):
        job = review_jobs.get_job(job_id)
        if job is not None and job.state != "running":
            return job
        await asyncio.sleep(0.01)
    raise AssertionError("作业没有在预期时间内结束")


@pytest.mark.asyncio
async def test_job_runs_in_background_and_reports_counts(monkeypatch) -> None:
    async def fake_approve(session, ids, *, manual=True):
        return {"accepted": len(ids), "rejected": 0, "skipped": 0, "flagged": 1, "raw_written": len(ids)}

    monkeypatch.setattr(review_jobs.collect_service, "approve_staging", fake_approve)

    job, started = review_jobs.start_or_current([1, 2, 3])
    assert started is True, "第一次提交应该真的启动作业"
    assert job.state == "running", "请求层面立刻返回，不能等管线跑完"

    done = await _wait_done(job.id)
    assert done.state == "done"
    assert done.accepted == 3
    assert done.raw_written == 3
    assert done.flagged == 1
    assert done.message.startswith("通过 3 条")


@pytest.mark.asyncio
async def test_second_click_does_not_run_the_same_batch_again(monkeypatch) -> None:
    gate = asyncio.Event()
    calls: list[list[int]] = []

    async def slow_approve(session, ids, *, manual=True):
        calls.append(list(ids))
        await gate.wait()
        return {"accepted": len(ids), "rejected": 0, "skipped": 0, "flagged": 0, "raw_written": len(ids)}

    monkeypatch.setattr(review_jobs.collect_service, "approve_staging", slow_approve)

    first, started_first = review_jobs.start_or_current([10, 11])
    second, started_second = review_jobs.start_or_current([10, 11])

    assert started_first and not started_second, "第二下点击只应拿到进度，不该再排一次入库"
    assert second.id == first.id

    gate.set()
    await _wait_done(first.id)
    assert calls == [[10, 11]], "同一批数据只许跑一次"


@pytest.mark.asyncio
async def test_failure_is_reported_instead_of_hanging(monkeypatch) -> None:
    async def boom(session, ids, *, manual=True):
        raise RuntimeError("LLM 挂了")

    monkeypatch.setattr(review_jobs.collect_service, "approve_staging", boom)

    job, _ = review_jobs.start_or_current([7])
    done = await _wait_done(job.id)
    assert done.state == "failed"
    assert "LLM 挂了" in done.message
    assert review_jobs.current_job() is None, "失败后要放开锁，否则再也提交不了"


def test_job_dict_is_frontend_friendly() -> None:
    job = review_jobs.ReviewJob(id="abc", ids=[1, 2])
    payload = job.as_dict()
    assert payload["job_id"] == "abc"
    assert payload["total"] == 2
    assert payload["state"] == "running"
    assert payload["elapsed"] >= 0


def test_history_is_pruned(monkeypatch) -> None:
    # 只留 MAX_JOBS 条：否则长时间运行内存里越积越多
    for i in range(review_jobs.MAX_JOBS + 5):
        job = review_jobs.ReviewJob(id=f"j{i}", ids=[i])
        job.state = "done"
        review_jobs._JOBS[job.id] = job
    review_jobs._prune()
    assert len(review_jobs._JOBS) <= review_jobs.MAX_JOBS


def test_unknown_job_returns_none() -> None:
    assert review_jobs.get_job("nope") is None
