from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, field_validator, model_validator

from app.core.dimensions.rubrics import (
    DIMENSION_ORDER,
    DIMENSIONS,
    SCALE_MAX,
    SCALE_MIN,
)


def _blank_if_none(value: object) -> object:
    """模型把"没有/缺失"写成 `null` 时，契约层归一成空串（而不是 ValidationError）。

    背景（2026-11-16，ab_test 实测）：提示词已经要求"缺失用 null/[]"，但 deepseek 仍会
    在 `practice.work_experiences[].period` 上给 `null`；而字段声明是 `period: str = ""`
    → `ParsedResume.model_validate()` 抛 ValidationError → 整份解析降级成空对象
    （P31「一条不合规 → 整单降级」的活样本；4 次对照实验里 3 次因此失败）。
    这些字段的语义本就是"可空文本框"，归一成 `""` 不丢信息，也不会让下游遇到 None。
    """
    return "" if value is None else value


#: 允许模型输出 null、但归一到空串的短文本字段（经历类条目的名称/角色/时间/描述）。
#: 与 `BasicInfo`/`Education` 不同：它们的字段本就声明为 `str | None`，None 有意义；
#: 这里的字段在库/前端一律按字符串用，None 只会制造"整单失败"。
BlankableStr = Annotated[str, BeforeValidator(_blank_if_none)]


def _ensure_tenth(value: float, field: str) -> float:
    """校验「精确到 0.1」并返回 round 到 1 位的值。

    不能写 `value * 10 % 1 == 0`：二进制浮点对 0.1 不精确（`6.3 * 10 % 1` 会得到
    1e-15 级别残差），合法输入被误判 —— 与项目里已踩过的 numpy 真值判断是同款坑。
    """
    number = float(value)
    rounded = round(number, 1)
    if abs(number - rounded) > 1e-9:
        raise ValueError(f"{field} 必须精确到 0.1（收到 {value}）")
    if not (SCALE_MIN - 1e-9 <= rounded <= SCALE_MAX + 1e-9):
        raise ValueError(
            f"{field} 超出 {SCALE_MIN:.0f}-{SCALE_MAX:.0f} 范围（收到 {value}）"
        )
    return rounded


class BasicInfo(BaseModel):
    name: str | None = None
    gender: str | None = None
    age: int | None = None
    phone: str | None = None
    email: str | None = None
    school: str | None = None
    degree: str | None = None
    major: str | None = None
    graduation_year: int | None = None


class ExpectedSalary(BaseModel):
    min: float | None = None
    max: float | None = None
    currency: str = "CNY"
    raw: str | None = None


class Intention(BaseModel):
    target_industry: list[str] = Field(default_factory=list)
    target_position: list[str] = Field(default_factory=list)
    target_city: list[str] = Field(default_factory=list)
    expected_salary: ExpectedSalary = Field(default_factory=ExpectedSalary)
    employment_type: str | None = None
    job_level: str | None = None


class Traits(BaseModel):
    personality_tags: list[str] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    values: list[str] = Field(default_factory=list)
    self_evaluation: str | None = None
    evidence: list[str] = Field(default_factory=list)


class CampusExperience(BaseModel):
    org: BlankableStr = ""
    role: BlankableStr = ""
    period: BlankableStr = ""
    description: BlankableStr = ""
    skills_used: list[str] = Field(default_factory=list)
    is_leadership: bool = False


class WorkExperience(BaseModel):
    company: BlankableStr = ""
    position: BlankableStr = ""
    period: BlankableStr = ""
    description: BlankableStr = ""
    achievements: list[str] = Field(default_factory=list)
    skills_used: list[str] = Field(default_factory=list)


class Project(BaseModel):
    name: BlankableStr = ""
    role: BlankableStr = ""
    period: BlankableStr = ""
    description: BlankableStr = ""
    tech_stack: list[str] = Field(default_factory=list)
    achievements: list[str] = Field(default_factory=list)
    is_original: bool = False


class Competition(BaseModel):
    name: BlankableStr = ""
    award: BlankableStr = ""
    period: BlankableStr = ""


class Practice(BaseModel):
    campus_experiences: list[CampusExperience] = Field(default_factory=list)
    work_experiences: list[WorkExperience] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    competitions: list[Competition] = Field(default_factory=list)


class SoftSkills(BaseModel):
    tags: list[str] = Field(default_factory=list)
    scored: dict[str, float] = Field(default_factory=dict)
    evidence: dict[str, str] = Field(default_factory=dict)


class Education(BaseModel):
    school: str | None = None
    degree: str | None = None
    major: str | None = None
    gpa: str | None = None
    rank: str | None = None
    period: str | None = None


class HardSkills(BaseModel):
    tags: list[str] = Field(default_factory=list)
    scored: dict[str, float] = Field(default_factory=dict)
    education: Education = Field(default_factory=Education)
    certificates: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)


# ── 证据池（C 方案，2026-11-17）────────────────────────────────────────────────
#: `EvidenceItem.type` 的**唯一取值清单**（提示词与校验共用）。
#: 用 `str` + 这个清单而不是 pydantic `Literal`：模型偶尔会输出枚举外的值，
#: `Literal` 会把"一条脏证据"升级成"整份 ParsedResume 校验失败"（P31 的老坑）；
#: 这里容忍，由服务层 `evidence.normalize_pool()` 归一/丢弃。
EVIDENCE_TYPE_VALUES: tuple[str, ...] = (
    "work",
    "project",
    "course",
    "cert",
    "education",
    "intention",
    "soft",
    "other",
)

#: 证据来源：简历抽取 vs 用户补充（补充也要留证据，否则"有分必有证据"不变式破）
EVIDENCE_SOURCE_VALUES: tuple[str, ...] = ("resume", "user_supplement")

#: 单维评分状态：ok / 无证据 / 打分失败 / 用户声明"暂时没有"
SUB_DIM_STATUS_VALUES: tuple[str, ...] = ("ok", "no_evidence", "failed", "declared_absent")


def _none_to_empty_list(value: object) -> object:
    """模型把空数组写成 `null` 时归一成 `[]`（同 `_blank_if_none` 的容错思路）。"""
    return [] if value is None else value


class EvidenceItem(BaseModel):
    """一条**可被打分引用**的事实证据（C 方案核心契约）。

    原则：**抽取只做事实归位**，这一条就是"简历里的一句话/一段经历"；
    `id` 是六维分数回指的锚点，所以服务层必须保证池内唯一。
    """

    #: 池内唯一（抽取用 `p1..pN`；用户补充用 `supp:<维>:<轮次>`）。
    #: 允许空串：模型偶尔漏 id，由 `evidence.normalize_pool()` 补号后入库。
    id: BlankableStr = ""
    #: 取值见 `EVIDENCE_TYPE_VALUES`（容忍越界值，服务层归一为 `other`）
    type: BlankableStr = "other"
    title: BlankableStr = ""
    #: 原文摘述（建议 ≤120 字；服务层会截断，不在契约层硬失败）
    text: BlankableStr = ""
    skills: list[str] = Field(default_factory=list)
    #: 这条证据能支撑哪些顶层维度（模型多标签；服务层按 DIMENSION_ORDER 白名单过滤）
    supports_dimensions: list[str] = Field(default_factory=list)
    #: 来自五层的哪一块（如 `practice.work_experiences[0]`），用于"双投影"一致性校验
    source_layer: str | None = None
    source: Literal["resume", "user_supplement"] = "resume"

    @field_validator("skills", "supports_dimensions", mode="before")
    @classmethod
    def _null_to_list(cls, value: object) -> object:
        return _none_to_empty_list(value)


class ParsedResume(BaseModel):
    basic_info: BasicInfo = Field(default_factory=BasicInfo)
    intention: Intention = Field(default_factory=Intention)
    traits: Traits = Field(default_factory=Traits)
    practice: Practice = Field(default_factory=Practice)
    soft_skills: SoftSkills = Field(default_factory=SoftSkills)
    hard_skills: HardSkills = Field(default_factory=HardSkills)
    dimension_scoring: DimensionScoring | None = None
    #: 证据池（可溯源）；旧数据没有该键 → 默认 []，读取侧不报错。
    evidence_pool: list[EvidenceItem] = Field(default_factory=list)


# 维度定义**唯一来源**在 `app.core.dimensions.rubrics`（两侧共用一套维度 + 两套评分标准）。
# 这里只做 re-export，保证 `from app.core.resume_agent.schemas import TOP_DIMENSIONS` 仍然可用，
# 同时避免"学生侧一份、岗位侧又一份"的漂移（2026-09-27 P5 口径统一）。
TOP_DIMENSIONS = list(DIMENSION_ORDER)

SUB_DIMENSIONS: dict[str, list[str]] = {dim: list(subs) for dim, subs in DIMENSIONS.items()}

ALL_SUB_DIM_KEYS = [sub for subs in SUB_DIMENSIONS.values() for sub in subs]


class SubDimensionScores(BaseModel):
    """单个顶层维度的评分。

    ⚠️ 2026-10-25 十分制（设计稿 `docs/六维评分量表-十分制-设计稿.md`）：
    - 量程 1.0–10.0，**步长 0.1**（校验用 `round(x,1)==x`，不用 `x*10 % 1`，浮点会误判）；
    - `score` 允许 `None` —— 表示**该维在输入里没有可指认证据**（不是 1 分，也不是 0 分）；
    - 此时 `sub_dimensions` 一并留空，避免"顶层缺失、子维却有分"的自相矛盾。
    """

    score: float | None = Field(default=None, ge=SCALE_MIN, le=SCALE_MAX)
    sub_dimensions: dict[str, float | None] = Field(default_factory=dict)
    # ── 证据溯源（C 方案，2026-11-17；全部可选，旧数据/旧快照反序列化不受影响）──
    #: 该维分数引用的证据池条目 id（服务层校验"有分必有引用"且引用闭合）
    evidence_refs: list[str] = Field(default_factory=list)
    #: 打分时依据的关键摘句（≤40 字，前端展示"凭什么"）
    snippet: str | None = None
    #: 打分理由（只说明依据哪条证据、对照哪档锚点）
    reason: str | None = None
    #: 该维在本轮的打分状态（缺证据/失败/用户声明"暂时没有"都不等于 1 分）
    status: Literal["ok", "no_evidence", "failed", "declared_absent"] = "ok"
    #: 实际产出该分数的模型（排障用，不参与匹配）
    model: str | None = None

    @field_validator("evidence_refs", mode="before")
    @classmethod
    def _null_refs_to_list(cls, value: object) -> object:
        return _none_to_empty_list(value)

    @field_validator("score")
    @classmethod
    def validate_score_step(cls, v: float | None) -> float | None:
        if v is None:
            return None
        return _ensure_tenth(v, "score")

    @field_validator("sub_dimensions")
    @classmethod
    def validate_sub_range(cls, v: dict[str, float | None]) -> dict[str, float | None]:
        for key, val in v.items():
            if val is None:
                continue
            if not (SCALE_MIN - 1e-9 <= val <= SCALE_MAX + 1e-9):
                raise ValueError(
                    f"Sub-dimension '{key}' score {val} out of "
                    f"{SCALE_MIN:.0f}-{SCALE_MAX:.0f} range"
                )
            _ensure_tenth(val, f"sub-dimension '{key}'")
        return v

    @model_validator(mode="after")
    def validate_missing_consistency(self) -> "SubDimensionScores":
        """顶层缺失时子维必须为空；顶层有分时子维平均应与之一致（容差 0.15）。"""
        if self.score is None:
            scored = {k: v for k, v in self.sub_dimensions.items() if v is not None}
            if scored:
                raise ValueError(
                    f"Top dimension score is null but sub_dimensions have scores: {sorted(scored)}"
                )
            return self
        values = [v for v in self.sub_dimensions.values() if v is not None]
        if values:
            average = sum(values) / len(values)
            if abs(average - self.score) > 0.15:
                raise ValueError(
                    f"Top score {self.score} disagrees with sub-dimension average "
                    f"{round(average, 2)}（顶层分必须等于子维等权平均）"
                )
        return self


class DimensionScoring(BaseModel):
    """六个顶层维度的评分容器。

    `dimensions` 必须**六个键齐全**，但每个键的值可以是 `None`（该维缺证据）。
    `total_dim_score` = 非空顶层维度的等权平均；**全为 None 时不输出**（保持 `None`）。
    """

    profile_type: str = Field(default="candidate", pattern=r"^(candidate|job)$")
    total_dim_score: float | None = Field(default=None, ge=SCALE_MIN, le=SCALE_MAX)
    dimensions: dict[str, SubDimensionScores | None] = Field(...)

    @field_validator("total_dim_score")
    @classmethod
    def validate_total_step(cls, v: float | None) -> float | None:
        if v is None:
            return None
        return _ensure_tenth(v, "total_dim_score")

    @field_validator("dimensions")
    @classmethod
    def validate_all_six(
        cls, v: dict[str, SubDimensionScores | None]
    ) -> dict[str, SubDimensionScores | None]:
        missing = set(TOP_DIMENSIONS) - set(v.keys())
        if missing:
            raise ValueError(f"Missing top dimensions: {missing}")
        return v

    @model_validator(mode="after")
    def derive_total(self) -> "DimensionScoring":
        scores = [
            detail.score
            for detail in self.dimensions.values()
            if detail is not None and detail.score is not None
        ]
        if not scores:
            # 六维全缺失：total 无定义。调用方据此判断「画像不完整」并引导补充。
            object.__setattr__(self, "total_dim_score", None)
            return self
        if self.total_dim_score is None:
            object.__setattr__(
                self, "total_dim_score", round(sum(scores) / len(scores), 1)
            )
        return self
