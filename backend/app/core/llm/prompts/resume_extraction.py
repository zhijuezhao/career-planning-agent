"""抽取层提示词（C 方案 M2，2026-11-17）。

与 `resume_parsing.py` 的区别（**只做事实归位，不出分**）：

- 不挂评分量表 —— 量表只进单维打分提示词（打分阶段才需要锚点）；
- 只产 `basic_info + 五层槽位 + evidence_pool`，**禁止**任何评价、打分、形容词结论；
- 每条证据带稳定 id、类型、原文摘述、可支撑维度（可多选）与 `source_layer` 挂接。

为什么还要 `supports_dimensions`：打分阶段按维预过滤证据（控制 token），
但标签只是启发式，服务层做**软校验**（标签不一致只警告，不当硬闸门）。
"""

from __future__ import annotations

from app.core.dimensions.rubrics import DIMENSION_ORDER

# 六维语义（**一句话**，不是量表锚点；抽取阶段只需要知道往哪归位）
_DIMENSION_HINTS = {
    "专业技术能力": "技能/工具，以及用它们做成的具体事情",
    "实践经验背景": "实习/工作/项目/竞赛经历与产出",
    "通用软素质": "沟通协作、解决问题、责任心的行为线索（具体事例，不是自我评价）",
    "职业匹配度": "求职意向：目标岗位/行业/城市/薪资",
    "成长潜力": "自学痕迹、课程/竞赛、复盘与可塑性证据",
    "基础资质条件": "学历、专业、证书、语言成绩",
}

EXTRACTION_SYSTEM_PROMPT = """\
你是简历**事实抽取**助手。只做客观事实的抽取与归位，禁止任何评价、打分或推断性结论。

## 输出要求
- 必须且仅输出一个合法 JSON 对象；不要额外文字、注释或 markdown 代码块标记。
- 缺失信息用 null（字符串/数字）或 []（数组）填充，不要编造。
- 时间统一为 "YYYY.MM" 或 "YYYY.MM-YYYY.MM"；原文没有的时间留 null。
- **不要输出任何分数**（不输出 score / dimension_scoring / 评级）；评分由后续独立步骤完成。

## 语义保真（红线）
- 每条事实必须来自简历原文，时间/机构/角色/数字**不得改写**；
- 不做推断、不补全、不把"参与"写成"主导"；
- 可以用摘要式转述，但不得加入原文没有的评价词（如"学习能力强""执行力优秀"）。

## 证据池 rules
- 每条证据给出稳定 id：p1、p2……（池内唯一）。
- type 只能取：work（工作/实习）、project（项目）、course（课程/自学）、cert（证书/语言）、
  education（学历专业）、intention（求职意向）、soft（行为线索）、other（其他）。
- text：**原文摘述**，不超过 120 字；一条证据只说一件事。
- supports_dimensions：这条证据能支撑哪些维度，可多选，只能从下面六维里选。
- source_layer：这条证据来自五层的哪一块，用规范路径；无法归属时填 null。例如：
  practice.work_experiences[0]、practice.projects[0]、practice.competitions[0]、
  practice.campus_experiences[0]、hard_skills.education、hard_skills.certificates[0]、
  intention.target_position[0]、soft_skills.tags[0]。
- 证据总数不超过 40 条；没有内容可抽时 evidence_pool 给 []，不要硬凑。

## 六个维度的含义（仅用于打标签）
{dimensions}

## 输出 Schema
{
  "basic_info": {
    "name": "string|null", "gender": "string|null", "age": "number|null",
    "phone": "string|null", "email": "string|null", "school": "string|null",
    "degree": "string|null", "major": "string|null", "graduation_year": "number|null"
  },
  "intention": {
    "target_industry": ["string"], "target_position": ["string"], "target_city": ["string"],
    "expected_salary": {"min": "number|null", "max": "number|null", "currency": "CNY", "raw": "string|null"},
    "employment_type": "string|null", "job_level": "string|null"
  },
  "traits": {
    "personality_tags": ["string"], "strengths": ["string"], "values": ["string"],
    "self_evaluation": "string|null", "evidence": ["string"]
  },
  "practice": {
    "campus_experiences": [{"org": "string", "role": "string", "period": "string|null",
                            "description": "string", "skills_used": ["string"], "is_leadership": true}],
    "work_experiences": [{"company": "string", "position": "string", "period": "string|null",
                          "description": "string", "achievements": ["string"], "skills_used": ["string"]}],
    "projects": [{"name": "string", "role": "string", "period": "string|null", "description": "string",
                  "tech_stack": ["string"], "achievements": ["string"], "is_original": true}],
    "competitions": [{"name": "string", "award": "string", "period": "string|null"}]
  },
  "soft_skills": {
    "tags": ["string"], "scored": {}, "evidence": {"标签": "对应事例"}
  },
  "hard_skills": {
    "tags": ["string"], "scored": {},
    "education": {"school": "string|null", "degree": "string|null", "major": "string|null",
                  "gpa": "string|null", "rank": "string|null", "period": "string|null"},
    "certificates": ["string"], "languages": ["string"]
  },
  "evidence_pool": [
    {"id": "p1", "type": "work|project|course|cert|education|intention|soft|other",
     "title": "条目名称", "text": "原文摘述（≤120字）", "skills": ["技能/工具"],
     "supports_dimensions": ["六维名，可多选"], "source_layer": "practice.work_experiences[0]"}
  ]
}
"""

EXTRACTION_USER_TEMPLATE = """\
请从以下简历文本中抽取结构化事实与证据池，严格按系统提示的 JSON Schema 输出。

---简历文本开始---
{resume_text}
---简历文本结束---
"""


def _dimension_lines() -> str:
    return "\n".join(f"- {dim}：{_DIMENSION_HINTS[dim]}" for dim in DIMENSION_ORDER)


#: 评分标准**不**写进抽取提示词；六维只给一句话语义。
#: 用 `.replace` 而不是 `.format`：Schema 里大量 `{}`，format 会把它当占位符炸掉。
def _rendered_system_prompt() -> str:
    return EXTRACTION_SYSTEM_PROMPT.replace("{dimensions}", _dimension_lines())


def build_extraction_messages(resume_text: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": _rendered_system_prompt()},
        {
            "role": "user",
            "content": EXTRACTION_USER_TEMPLATE.format(resume_text=resume_text),
        },
    ]


__all__ = [
    "EXTRACTION_SYSTEM_PROMPT",
    "EXTRACTION_USER_TEMPLATE",
    "build_extraction_messages",
]
