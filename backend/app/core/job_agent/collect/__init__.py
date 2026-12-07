"""采集包：导入适配器以触发注册。"""

from app.core.job_agent.collect.adapters import boss, shixiseng, zhaopin  # noqa: F401

__all__ = ["boss", "shixiseng", "zhaopin"]
