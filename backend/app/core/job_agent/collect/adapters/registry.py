"""适配器注册表（F2）：新增站点 = 一个类 + 注册，不改工作流。"""

from __future__ import annotations

from typing import Protocol

from app.core.job_agent.collect.types import CollectTarget, RawJobRow


class JobSourceAdapter(Protocol):
    name: str

    async def fetch(self, target: CollectTarget) -> list[RawJobRow]: ...


JOB_SOURCE_ADAPTERS: dict[str, type] = {}


def register_source(name: str):
    def deco(cls):
        JOB_SOURCE_ADAPTERS[name] = cls
        return cls

    return deco


def get_source(name: str) -> JobSourceAdapter:
    cls = JOB_SOURCE_ADAPTERS.get(name)
    if cls is None:
        raise ValueError(f"未知采集源: {name}")
    return cls()


__all__ = ["JOB_SOURCE_ADAPTERS", "JobSourceAdapter", "get_source", "register_source"]
