"""S4.5 工作流白板：说明书 + 步骤记录 → 节点状态。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from app.core.job_agent.workflows.spec import WORKFLOW_SPECS, get_spec
from app.domain.services.workflow_board_service import build_board

_T0 = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)


def _task(status="running", task_type="job_collect", **kw):
    base = dict(
        id=1,
        task_key="k",
        task_type=task_type,
        adapter="boss_browser",
        status=status,
        progress=10,
        error=None,
        summary_text=None,
        started_at=_T0,
        finished_at=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _step(key, status="completed", attempt=1, started_at=None, message=None, error=None):
    return SimpleNamespace(
        step_key=key,
        step_name=key,
        attempt=attempt,
        status=status,
        message=message,
        error=error,
        stats=None,
        started_at=started_at or _T0,
        finished_at=None if status == "running" else _T0 + timedelta(minutes=1),
    )


def test_spec_covers_documented_task_types():
    """说明书必须和真实工作流的步骤名对得上，不能让白板画出根本不存在的步骤。"""
    assert [s.key for s in get_spec("job_collect").steps] == [
        "load_targets",
        "fetch_and_stage",
        "pipeline",
    ]
    assert [s.key for s in get_spec("industry_automation").steps] == [
        "load_targets",
        "fetch_and_stage",
        "pipeline",
    ]
    assert get_spec("import") is not None
    assert get_spec("noop") is None  # 冒烟任务没有说明书，只显示真实步骤
    assert get_spec(None) is None
    for spec in WORKFLOW_SPECS.values():
        payload = spec.to_dict()
        assert payload["title"] and payload["purpose"]
        for step in payload["steps"]:
            assert step["title"] and step["detail"] and step["on_failure"]


def test_running_task_marks_current_and_pending():
    board = build_board(
        _task(status="running"),
        [_step("load_targets"), _step("fetch_and_stage", status="running")],
    )
    assert board["workflow"]["task_type"] == "job_collect"
    assert [n["status"] for n in board["nodes"]] == ["completed", "running", "pending"]
    assert board["current_node"] == "fetch_and_stage"
    assert board["failed_node"] is None
    assert board["terminal"] is False
    assert board["counts"] == {"completed": 1, "running": 1, "pending": 1}
    assert board["nodes"][0]["started_at"] == _T0.isoformat()


def test_failed_step_blocks_following_nodes():
    board = build_board(
        _task(status="failed", error="登录状态已失效"),
        [
            _step("load_targets"),
            _step("fetch_and_stage", status="failed", error="登录状态已失效", message="0/3"),
            _step("pipeline", status="failed", error="upstream failed"),
        ],
    )
    statuses = [n["status"] for n in board["nodes"]]
    assert statuses == ["completed", "failed", "failed"]
    assert board["failed_node"] == "fetch_and_stage"
    assert board["task"]["error"] == "登录状态已失效"


def test_failure_without_step_record_marks_rest_blocked():
    board = build_board(
        _task(status="failed", error="boom"),
        [_step("load_targets", status="failed", error="没有可采目标")],
        spec=get_spec("industry_automation"),
    )
    assert [n["status"] for n in board["nodes"]] == ["failed", "blocked", "blocked"]
    assert board["failed_node"] == "load_targets"
    assert board["current_node"] is None


def test_terminal_task_shows_unrecorded_steps_as_skipped():
    board = build_board(
        _task(status="awaiting_review"),
        [_step("load_targets"), _step("fetch_and_stage"), _step("pipeline")],
    )
    assert [n["status"] for n in board["nodes"]] == ["completed", "completed", "completed"]
    assert board["terminal"] is True

    board2 = build_board(_task(status="cancelled"), [])
    assert [n["status"] for n in board2["nodes"]] == ["skipped", "skipped", "skipped"]
    assert board2["current_node"] is None


def test_latest_attempt_wins():
    older = _step("load_targets", status="failed", attempt=1, started_at=_T0)
    newer = _step("load_targets", status="completed", attempt=2, started_at=_T0 + timedelta(minutes=2))
    board = build_board(_task(), [older, newer])
    assert board["nodes"][0]["status"] == "completed"
    assert board["nodes"][0]["attempt"] == 2


def test_steps_outside_spec_are_still_visible():
    board = build_board(_task(status="completed", task_type="noop"), [_step("smoke", status="completed")])
    assert board["workflow"] is None
    assert [n["key"] for n in board["nodes"]] == ["smoke"]
    assert board["nodes"][0]["title"] == "smoke"


def test_spec_step_without_record_is_pending_before_terminal():
    board = build_board(_task(status="pending"), [], spec=get_spec("job_collect"))
    assert [n["status"] for n in board["nodes"]] == ["pending", "pending", "pending"]
    assert board["current_node"] == "load_targets"


@pytest.mark.parametrize("status", ["completed", "failed", "cancelled", "awaiting_review", "archived"])
def test_terminal_statuses_cover_runner_outcomes(status):
    assert build_board(_task(status=status), [])["terminal"] is True
