"""工作流"说明书"（S4.5）：任务类型 → 有哪几步、每步干什么、失败意味着什么。

为什么单独写一份：管理端白板不能靠"猜"步骤名。步骤顺序、标题、失败含义都写在这里，
前端只负责画；后端跑任务时用的 step_key 必须在这里能对上（有测试守着这条）。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class StepSpec:
    """一个可展示的工作流节点。"""

    key: str  # 与 TaskContext.step(key, ...) 完全一致
    title: str  # 白板上显示的名字
    detail: str  # 这一步在做什么（给使用者看，不是给人看代码）
    on_failure: str  # 失败意味着什么、下一步该怎么办

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "title": self.title,
            "detail": self.detail,
            "on_failure": self.on_failure,
        }


@dataclass(frozen=True, slots=True)
class WorkflowSpec:
    task_type: str
    title: str
    purpose: str
    steps: tuple[StepSpec, ...]

    def to_dict(self) -> dict:
        return {
            "task_type": self.task_type,
            "title": self.title,
            "purpose": self.purpose,
            "steps": [step.to_dict() for step in self.steps],
        }


LOAD_TARGETS = StepSpec(
    key="load_targets",
    title="加载采集目标",
    detail="把关键词/已审核岗位族变成这一次要采集的目标（标题 + 城市 + 条数上限）。",
    on_failure="说明没有可采目标：检查关键词是否为空、岗位族是否已审核通过。",
)

FETCH_AND_STAGE = StepSpec(
    key="fetch_and_stage",
    title="抓取并暂存",
    detail="逐个目标抓岗位 → 过闸门（字段完整/薪资可读）→ 写入采集暂存；不合格的标拒收原因。",
    on_failure="采集源不可用：浏览器起不来、登录态失效、遇到验证码/风控，或页面结构变化。原因写在步骤里。",
)

PIPELINE = StepSpec(
    key="pipeline",
    title="清洗 / 筛选 / 聚合",
    detail="把本任务暂存的样本送进统一管线：清洗、按规则筛选、聚合出岗位画像。",
    on_failure="暂存样本不够或字段质量不足：看步骤统计里的最小样本门槛，必要时放宽条件重跑。",
)

TRANSFORM = StepSpec(
    key="transform",
    title="数据处理",
    detail="对导入的行做字段清洗与映射。",
    on_failure="字段映射或数据质量不达标，看步骤统计定位具体行。",
)

DISCOVER_INDUSTRIES = StepSpec(
    key="discover_industries",
    title="AI 发现行业与岗位族",
    detail="让模型根据你的方向描述给出行业和常见岗位族，写进行业字典与岗位族（已批准），不需要手输行业。",
    on_failure="模型不可用时不会编造：回落到行业字典里已有的已批准岗位族，汇报里会写明用的是哪一批。",
)

WORKFLOW_SPECS: dict[str, WorkflowSpec] = {
    "job_collect": WorkflowSpec(
        task_type="job_collect",
        title="岗位采集",
        purpose="只做采集：抓到岗位先落暂存，等人工确认后才进正式库；选「采集并入库」时直接进管线。",
        steps=(LOAD_TARGETS, FETCH_AND_STAGE, PIPELINE),
    ),
    "industry_automation": WorkflowSpec(
        task_type="industry_automation",
        title="行业自动化采集",
        purpose="采集 + 自动入库：抓取暂存后直接进统一管线，聚合成行业画像。",
        steps=(LOAD_TARGETS, FETCH_AND_STAGE, PIPELINE),
    ),
    "industry_discovery": WorkflowSpec(
        task_type="industry_discovery",
        title="AI 自主采集",
        purpose="不给关键词：模型先定行业和岗位族，再自动采集并入库，跑完在行业字典里能看到新岗位族。",
        steps=(DISCOVER_INDUSTRIES, LOAD_TARGETS, FETCH_AND_STAGE, PIPELINE),
    ),
    "import": WorkflowSpec(
        task_type="import",
        title="数据导入",
        purpose="把外部文件（Excel/CSV）按字段映射导入正式库。",
        steps=(TRANSFORM,),
    ),
}


def get_spec(task_type: str | None) -> WorkflowSpec | None:
    """取任务类型对应的工作流说明书；没登记的返回 None（白板只显示真实步骤）。"""
    return WORKFLOW_SPECS.get(str(task_type or ""))


__all__ = ["WORKFLOW_SPECS", "StepSpec", "WorkflowSpec", "get_spec"]
