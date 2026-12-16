"""任务汇报：模板必出，失败也出（F0；LLM 润色留到后续）。"""

from __future__ import annotations

from loguru import logger

from app.core.job_agent.tasks.context import TaskContext
from app.domain.models.agent_task import AgentTask

STATUS_TEXT = {
    "completed": "完成",
    "failed": "失败",
    "awaiting_review": "待审核",
    "cancelled": "已取消",
    "running": "进行中",
    "pending": "待执行",
}


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _collect_headline(task_type: str, stats: dict) -> str | None:
    """采集类任务的一句话结论：数字先说话，不写"任务完成"这种空话。"""
    collected = _int(stats.get("collected"))
    staged = _int(stats.get("staged"))
    rejected = _int(stats.get("rejected"))
    pipeline = stats.get("pipeline") if isinstance(stats.get("pipeline"), dict) else {}
    written = _int(pipeline.get("raw_written"))
    profiles = _int(pipeline.get("profiles"))
    discovery = stats.get("discovery") if isinstance(stats.get("discovery"), dict) else {}
    discovered = len(discovery.get("families") or []) if discovery else None

    if task_type == "industry_discovery" and collected is not None:
        parts = []
        if discovered:
            parts.append(f"AI 定下 {discovered} 个岗位族")
        parts.append(f"采集 {collected} 条")
        if written is not None:
            parts.append(f"入库 {written} 条")
        if profiles:
            parts.append(f"生成 {profiles} 个画像")
        if rejected:
            parts.append(f"拒收 {rejected} 条")
        return "、".join(parts)
    if task_type == "industry_automation" and collected is not None:
        parts = [f"采集 {collected} 条"]
        if written is not None:
            parts.append(f"入库 {written} 条")
        if profiles is not None:
            parts.append(f"生成 {profiles} 个画像")
        if rejected:
            parts.append(f"拒收 {rejected} 条")
        return "、".join(parts)
    if task_type == "job_collect" and collected is not None:
        parts = [f"采集 {collected} 条"]
        if staged:
            parts.append(f"{staged} 条进暂存")
        if written:
            parts.append(f"入库 {written} 条")
        if profiles:
            parts.append(f"生成 {profiles} 个画像")
        if rejected:
            parts.append(f"拒收 {rejected} 条")
        return "、".join(parts)
    return None


def _collect_bullets(ctx: TaskContext, task: AgentTask) -> list[str]:
    stats = ctx.stats or {}
    bullets: list[str] = []
    adapter = stats.get("adapter") or task.adapter
    if adapter:
        bullets.append(f"采集源：{adapter}")

    targets = _int(stats.get("targets"))
    if targets is not None:
        bullets.append(f"目标数：{targets}")

    discovery = stats.get("discovery") if isinstance(stats.get("discovery"), dict) else {}
    if discovery:
        source = "模型现定" if discovery.get("source") == "llm" else "行业字典已有"
        names = "、".join(str(item.get("title")) for item in (discovery.get("families") or [])[:6])
        bullets.append(f"行业来源：{source}")
        if discovery.get("industries"):
            bullets.append(
                "行业：" + "、".join(str(item.get("name")) for item in discovery["industries"])
            )
        if names:
            bullets.append(f"岗位族：{names}")
        if discovery.get("note"):
            bullets.append(f"说明：{discovery['note']}")

    duplicated = _int(stats.get("duplicated"))
    if duplicated:
        bullets.append(f"重复岗位跳过：{duplicated} 条")

    pipeline = stats.get("pipeline") if isinstance(stats.get("pipeline"), dict) else {}
    if pipeline:
        accepted = _int(pipeline.get("accepted"))
        skipped = _int(pipeline.get("skipped"))
        detail = [f"通过 {accepted or 0}"]
        if skipped:
            detail.append(f"跳过 {skipped}")
        bullets.append("管线：" + "、".join(detail))

    quota = stats.get("quota") if isinstance(stats.get("quota"), dict) else {}
    if quota.get("enabled"):
        rounds = quota.get("rounds") or []
        gaps = quota.get("shortages") or []
        detail = [f"每组要凑够 {quota.get('min_postings') or 5} 条"]
        if rounds:
            detail.append(f"补采 {len(rounds)} 轮共 {sum(int(r.get('gained') or 0) for r in rounds)} 条")
        elif gaps:
            detail.append("首轮已够数，无需补采")
        if gaps:
            target = quota.get("min_postings") or 5
            detail.append(
                "还差：" + "、".join(f"{item.get('title')} {item.get('have')}/{target}" for item in gaps[:5])
            )
        reasons = {
            "filled": "已凑满",
            "no_gain": "补不到了（平台已采空）",
            "no_targets_left": "没有可补的岗位了",
            "max_rounds": "到补采轮数上限，先入库等下次",
        }
        if quota.get("stop_reason") in reasons:
            detail.append(reasons[quota["stop_reason"]])
        bullets.append("画像配额：" + "；".join(detail))

    # 提前停下的原因（风控中断 / 预算用尽 / 补采中断）必须写出来，
    # 否则任务只显示"采集 0 条（已完成）"，看的人以为白跑、不知道是被平台拦了。
    stop_reason = stats.get("stop_reason")
    if stop_reason and str(stop_reason) != "filled":
        bullets.append(f"提前停止：{stop_reason}")

    if task.status == "awaiting_review":
        bullets.append("下一步：去「自动化 → 运行记录」审批暂存样本")
    return bullets


class SummaryService:
    """把任务状态与步骤统计渲染成 {headline, bullets, actions, warnings, metrics}。"""

    @staticmethod
    async def build(task: AgentTask, ctx: TaskContext) -> dict:
        warning_count = len(ctx.warnings)
        metrics = dict(ctx.stats or {})
        status_text = STATUS_TEXT.get(task.status, task.status)

        conclusion = _collect_headline(task.task_type, metrics)
        if task.status == "cancelled":
            # 取消不是"完成"：不能复用完成时的结论话术（那些数字往往还没落库）。
            done: list[str] = []
            collected_now = _int(metrics.get("collected"))
            if collected_now:
                done.append(f"已采到 {collected_now} 条")
            steps_done = _int(metrics.get("step_count"))
            if steps_done:
                done.append(f"进行到第 {steps_done} 步")
            tail = f"（{'，'.join(done)}）" if done else ""
            headline = f"任务已取消{tail}，没写完的数据不会入库"
        elif conclusion:
            headline = f"{conclusion}（{status_text}）"
        else:
            headline = f"{task.task_type} 任务{status_text}"
        if task.error:
            headline += f"：{task.error[:80]}"

        bullets = _collect_bullets(ctx, task)
        bullets.append(f"步骤统计：{metrics.get('step_count', 0)} 步，警告 {warning_count} 条")

        if task.error:
            bullets.append(f"失败原因：{task.error[:300]}")
        if task.started_at and task.finished_at:
            elapsed = (task.finished_at - task.started_at).total_seconds()
            minutes, seconds = divmod(int(elapsed), 60)
            spent = f"{minutes}m{seconds}s" if minutes else f"{seconds}s"
            bullets.append(f"耗时：{spent}")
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
