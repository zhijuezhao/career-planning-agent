"""任务工作流包：导入内置工作流以触发注册。"""

from app.core.job_agent.workflows import industry_automation, job_collect, noop  # noqa: F401

__all__ = ["industry_automation", "job_collect", "noop"]
