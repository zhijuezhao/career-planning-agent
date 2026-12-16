"""任务工作流包：导入内置工作流以触发注册。"""

from app.core.job_agent.workflows import (  # noqa: F401
    industry_automation,
    industry_discovery,
    job_collect,
    noop,
)

__all__ = ["industry_automation", "industry_discovery", "job_collect", "noop"]
