"""任务汇报：模板必出，失败也出（F0；LLM 润色留到后续）。"""

from __future__ import annotations

from loguru import logger

from app.core.job_agent.tasks.context import TaskContext
from app.domain.models.agent_task import AgentTask


class SummaryService:
    """把任务状态与步骤统计渲染成 {headline, bullets, actions, warnings, metrics}。"""

    @staticmethod
    async def build(task: AgentTask, ctx: TaskContext) -> dict:
        warning_count = len(ctx.warnings)
        metrics = dict(ctx.stats or {})
        status_text = {
            "completed": "完成",
            "failed": "失败",
            "awaiting_review": "待审核",
            "cancelled": "已取消",
        }.get(task.status, task.status)
        headline = f"{task.task_type} 任务{status_text}"
        if task.error:
            headline += f"：{task.error[:80]}"

        bullets = [
            f"步骤统计：{metrics.get('step_count', 0)} 步，警告 {warning_count} 条",
        ]
        if task.error:
            bullets.append(f"失败原因：{task.error[:300]}")
        if task.started_at and task.finished_at:
            elapsed = (task.finished_at - task.started_at).total_seconds()
            bullets.append(f"耗时：{elapsed:.1f}s")
            metrics["elapsed_s"] = round(elapsed, 3)

        return {
            "headline": headline,
            "bullets": bullets,
            "actions": [],
            "warnings": list(ctx.warnings),
            "metrics": metrics,
        }

    @staticmethod
    def render_text(summary: dict) -> str:
        lines = [summary.get("headline") or "任务完成"]
        for bullet in summary.get("bullets") or []:
            lines.append(f"- {bullet}")
        for warning in summary.get("warnings") or []:
            lines.append(f"⚠ {warning}")
        return "\n".join(lines)


def log_summary(task: AgentTask, summary: dict) -> None:
    logger.info(
        "Task summary | task_id={} | status={} | headline={}",
        task.id,
        task.status,
        summary.get("headline"),
    )


__all__ = ["SummaryService", "log_summary"]
