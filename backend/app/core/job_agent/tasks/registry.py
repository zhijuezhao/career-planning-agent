"""任务工作流注册表（F0）。新增任务类型 = 一个类 + 装饰器。"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.job_agent.tasks.context import TaskContext

TASK_REGISTRY: dict[str, type] = {}


def register_task(task_type: str):
    """把工作流类注册到 task_type；重复注册直接覆盖（测试可临时替换）。"""

    def deco(cls):
        TASK_REGISTRY[task_type] = cls
        return cls

    return deco


def get_workflow(task_type: str, ctx: "TaskContext"):
    """按 task_type 实例化工作流；未知类型抛 ValueError。"""
    cls = TASK_REGISTRY.get(task_type)
    if cls is None:
        raise ValueError(f"未知任务类型: {task_type}")
    return cls(ctx)


__all__ = ["TASK_REGISTRY", "get_workflow", "register_task"]
