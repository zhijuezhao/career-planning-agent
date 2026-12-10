"""任务白板（S4.5）：把"说明书 + 真实步骤记录"拼成前端可直接画的状态。

设计原则：
- 说明书（`workflows/spec.py`）负责顺序与解释，数据库步骤负责真实状态；
- 没有记录的步骤不编造状态：任务还在跑就是"等待"，任务已结束就是"未执行"（跳过）；
- 前面有步骤失败，后面的步骤标"被阻断"，避免使用者以为"还在继续跑"；
- 说明书里没登记的步骤（如 noop 冒烟任务）也照样显示，不丢信息。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from app.core.job_agent.workflows.spec import WorkflowSpec, get_spec

#: 任务已经不会再推进的状态（白板可以停止刷新）。
TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "awaiting_review", "archived"})


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _latest_steps(steps: Iterable[Any]) -> dict[str, Any]:
    """按 step_key 取"最新一次尝试"（同 key 多次重试时以 attempt 大、开始时间晚的为准）。"""
    latest: dict[str, Any] = {}
    for step in steps:
        current = latest.get(step.step_key)
        if current is None:
            latest[step.step_key] = step
            continue
        if (step.attempt or 0) >= (current.attempt or 0) and (step.started_at or datetime.min) >= (
            current.started_at or datetime.min
        ):
            latest[step.step_key] = step
    return latest


def _node(key: str, spec_part: Any, step: Any, *, terminal: bool, blocked: bool) -> dict:
    if step is None:
        status = "blocked" if blocked else ("skipped" if terminal else "pending")
        return {
            "key": key,
            "title": spec_part.title if spec_part else key,
            "detail": spec_part.detail if spec_part else "",
            "on_failure": spec_part.on_failure if spec_part else "",
            "status": status,
            "message": None,
            "error": None,
            "attempt": 0,
            "stats": None,
            "started_at": None,
            "finished_at": None,
        }
    return {
        "key": key,
        "title": spec_part.title if spec_part else (step.step_name or key),
        "detail": spec_part.detail if spec_part else "",
        "on_failure": spec_part.on_failure if spec_part else "",
        "status": step.status,
        "message": step.message,
        "error": step.error,
        "attempt": step.attempt,
        "stats": step.stats,
        "started_at": _iso(step.started_at),
        "finished_at": _iso(step.finished_at),
    }


def build_board(task: Any, steps: Iterable[Any], *, spec: WorkflowSpec | None = None) -> dict[str, Any]:
    """把任务 + 步骤拼成白板数据。`spec` 不传就按 task_type 查。"""
    spec = spec if spec is not None else get_spec(task.task_type)
    all_steps = list(steps)
    latest = _latest_steps(all_steps)
    terminal = task.status in TERMINAL_STATUSES

    nodes: list[dict] = []
    blocked = False
    for part in spec.steps if spec is not None else ():
        node = _node(part.key, part, latest.get(part.key), terminal=terminal, blocked=blocked)
        if node["status"] == "failed":
            blocked = True
        nodes.append(node)

    # 说明书之外的真实步骤也要显示（例如 noop 冒烟任务），避免"跑了但白板是空的"。
    known = {part.key for part in spec.steps} if spec is not None else set()
    for key, step in latest.items():
        if key in known:
            continue
        node = _node(key, None, step, terminal=terminal, blocked=blocked)
        if node["status"] == "failed":
            blocked = True
        nodes.append(node)

    counts: dict[str, int] = {}
    for node in nodes:
        counts[node["status"]] = counts.get(node["status"], 0) + 1

    failed = next((node for node in nodes if node["status"] == "failed"), None)
    return {
        "task": {
            "id": task.id,
            "task_key": task.task_key,
            "task_type": task.task_type,
            "adapter": task.adapter,
            "status": task.status,
            "progress": task.progress,
            "error": task.error,
            "summary_text": task.summary_text,
            "started_at": _iso(task.started_at),
            "finished_at": _iso(task.finished_at),
        },
        "workflow": spec.to_dict() if spec is not None else None,
        "nodes": nodes,
        "counts": counts,
        "terminal": terminal,
        "failed_node": (failed or {}).get("key"),
        "current_node": next(
            (node["key"] for node in nodes if node["status"] in ("running", "pending")), None
        ),
    }


__all__ = ["TERMINAL_STATUSES", "build_board"]
