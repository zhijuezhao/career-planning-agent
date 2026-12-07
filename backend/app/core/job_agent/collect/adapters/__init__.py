"""适配器包：导入即注册。"""

from app.core.job_agent.collect.adapters import boss, shixiseng, zhaopin  # noqa: F401
from app.core.job_agent.collect.adapters.registry import (
    JOB_SOURCE_ADAPTERS,
    get_source,
    register_source,
)

__all__ = ["JOB_SOURCE_ADAPTERS", "boss", "get_source", "register_source", "shixiseng", "zhaopin"]
