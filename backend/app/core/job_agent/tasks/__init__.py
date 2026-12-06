"""任务框架公开入口（导入 workflows 触发注册）。"""

from app.core.job_agent.tasks.context import TaskContext
from app.core.job_agent.tasks.registry import TASK_REGISTRY, get_workflow, register_task
from app.core.job_agent.tasks.runner import TaskRunner
from app.core.job_agent.tasks.summary import SummaryService
from app.core.job_agent.workflows import noop  # noqa: F401

__all__ = [
    "TASK_REGISTRY",
    "SummaryService",
    "TaskContext",
    "TaskRunner",
    "get_workflow",
    "register_task",
]
