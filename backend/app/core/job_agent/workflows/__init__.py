"""任务工作流包：导入内置工作流以触发注册。"""

from app.core.job_agent.workflows import noop  # noqa: F401

__all__ = ["noop"]
