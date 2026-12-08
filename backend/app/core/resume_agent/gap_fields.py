"""缺失维度的**补充表单规格**（Step 13，2026-10-26）。

用户拍板（Step 13 讨论）：
- 六维缺哪一维，就把**那一维该填的内容**返回给用户填（不是让用户自评分数）；
- 允许勾选「暂时没有这个维度的信息」—— 枚举回答，不是自由文本，避免歧义；
- 重评分只补缺失维（不重跑整份简历）。

本模块只放**数据**：每个维度要用户填什么、对应到 `ParsedResume` 的哪个部分。
前端按 `fields` 渲染表单，后端按 `layer` 把补充值合并回 `parsed_data`。
"""

from __future__ import annotations

from typing import Any

#: 每个字段：`key` 是合并进 `ParsedResume` 的键，`label` 给用户看，
#: `widget` 是前端控件提示（text / textarea / tags / entries）。
GAP_FIELDS: dict[str, dict[str, Any]] = {
    "专业技术能力": {
        "layer": "hard_skills",
        "hint": "你掌握的技术栈/工具，以及用它们做过的具体事情（一句话也行）",
        "fields": [
            {"key": "tags", "label": "技能（用顿号或逗号分隔）", "widget": "tags", "required": True},
            {
                "key": "certificates",
                "label": "相关证书（没有可留空）",
                "widget": "tags",
                "required": False,
            },
        ],
    },
    "实践经验背景": {
        "layer": "practice",
        "hint": "实习/项目/竞赛经历：做了什么、担任什么角色、有什么结果",
        "fields": [
            {
                "key": "entries",
                "label": "实践经历（可多条）",
                "widget": "entries",
                "required": True,
                "entry_fields": [
                    {"key": "name", "label": "名称（公司/项目/竞赛）"},
                    {"key": "role", "label": "你的角色"},
                    {"key": "period", "label": "时间（如 2025.03-2025.08）"},
                    {"key": "description", "label": "做了什么 / 结果"},
                ],
            }
        ],
    },
    "通用软素质": {
        "layer": "soft_skills",
        "hint": "能体现沟通协作/解决问题/执行力的**具体事例**（不写自我评价）",
        "fields": [
            {"key": "tags", "label": "软素质标签", "widget": "tags", "required": True},
            {
                "key": "evidence",
                "label": "对应事例（标签: 事例）",
                "widget": "textarea",
                "required": True,
            },
        ],
    },
    "职业匹配度": {
        "layer": "intention",
        "hint": "你的求职意向：想做什么岗位、哪个行业、哪个城市、期望薪资",
        "fields": [
            {"key": "target_position", "label": "目标岗位", "widget": "tags", "required": True},
            {"key": "target_industry", "label": "目标行业", "widget": "tags", "required": False},
            {"key": "target_city", "label": "期望城市", "widget": "tags", "required": False},
            {
                "key": "expected_salary",
                "label": "期望薪资（如 8k-12k）",
                "widget": "text",
                "required": False,
            },
        ],
    },
    "成长潜力": {
        "layer": "traits",
        "hint": "你的学习与成长证据：自学过什么、做过什么产出、遇到过什么挫折怎么调整",
        "fields": [
            {"key": "strengths", "label": "优势/学习方法", "widget": "tags", "required": False},
            {
                "key": "evidence",
                "label": "成长证据（课程/自学/竞赛/复盘）",
                "widget": "textarea",
                "required": True,
            },
        ],
    },
    "基础资质条件": {
        "layer": "hard_skills",
        "hint": "学历、专业、证书、语言成绩（这些是硬条件，填了才能评）",
        "fields": [
            {
                "key": "education",
                "label": "学历信息",
                "widget": "education",
                "required": True,
                "entry_fields": [
                    {"key": "school", "label": "学校"},
                    {"key": "degree", "label": "学历（本科/硕士…）"},
                    {"key": "major", "label": "专业"},
                ],
            },
            {"key": "certificates", "label": "证书", "widget": "tags", "required": False},
            {"key": "languages", "label": "语言成绩", "widget": "tags", "required": False},
        ],
    },
}

#: 「暂时没有」勾选项的文案（后端下发，前端不要自己编）
DECLARED_ABSENT_LABEL = "暂时没有这个维度的信息（匹配时该维不计入）"

__all__ = ["DECLARED_ABSENT_LABEL", "GAP_FIELDS"]
