import json

import pytest
from app.core.llm.prompts.resume_parsing import (
    RESUME_PARSING_SYSTEM_PROMPT,
    build_resume_parsing_messages,
)
from app.core.resume_agent.schemas import (
    ALL_SUB_DIM_KEYS,
    SUB_DIMENSIONS,
    TOP_DIMENSIONS,
    CampusExperience,
    Competition,
    DimensionScoring,
    EvidenceItem,
    ParsedResume,
    Project,
    SubDimensionScores,
    WorkExperience,
)


def test_prompt_contains_key_instructions():
    assert "JSON" in RESUME_PARSING_SYSTEM_PROMPT
    assert "basic_info" in RESUME_PARSING_SYSTEM_PROMPT
    assert "dimension_scoring" in RESUME_PARSING_SYSTEM_PROMPT
    # 2026-10-25 十分制：量程与"缺证据 null"都必须写进提示词
    assert "1–10 分制" in RESUME_PARSING_SYSTEM_PROMPT
    assert "1-5" not in RESUME_PARSING_SYSTEM_PROMPT
    assert "null" in RESUME_PARSING_SYSTEM_PROMPT
    assert "专业技术能力" in RESUME_PARSING_SYSTEM_PROMPT


def test_build_messages_structure():
    msgs = build_resume_parsing_messages("测试简历文本")
    assert len(msgs) == 2
    assert msgs[0]["role"] == "system"
    assert msgs[1]["role"] == "user"
    assert "测试简历文本" in msgs[1]["content"]


def test_parsed_resume_from_full_json():
    data = {
        "basic_info": {"name": "张三", "gender": "男", "age": 22, "school": "XX大学", "degree": "本科"},
        "intention": {"target_position": ["后端开发"], "target_city": ["上海"]},
        "traits": {"personality_tags": ["责任心强"], "strengths": ["逻辑分析"]},
        "practice": {
            "work_experiences": [{"company": "XX", "position": "实习", "period": "2023.07-2023.09"}],
            "projects": [{"name": "Demo", "role": "开发", "tech_stack": ["Java"]}],
        },
        "soft_skills": {"tags": ["沟通"], "scored": {"沟通": 75}},
        "hard_skills": {
            "tags": ["Java", "MySQL"],
            "scored": {"Java": 80},
            "education": {"school": "XX大学", "degree": "本科", "major": "CS"},
        },
    }
    parsed = ParsedResume.model_validate(data)
    assert parsed.basic_info.name == "张三"
    assert parsed.intention.target_position == ["后端开发"]
    assert parsed.hard_skills.tags == ["Java", "MySQL"]
    assert parsed.soft_skills.scored["沟通"] == 75


def test_parsed_resume_from_empty_json():
    parsed = ParsedResume.model_validate({})
    assert parsed.basic_info.name is None
    assert parsed.intention.target_position == []
    assert parsed.hard_skills.tags == []
    assert parsed.practice.projects == []
    assert parsed.dimension_scoring is None


def test_parsed_resume_roundtrip():
    original = ParsedResume(
        basic_info={"name": "李四", "school": "YY大学"},
        hard_skills={"tags": ["Python"], "scored": {"Python": 85}},
    )
    dumped = original.model_dump()
    restored = ParsedResume.model_validate(dumped)
    assert restored.basic_info.name == "李四"
    assert restored.hard_skills.scored["Python"] == 85


def test_top_dimensions_count():
    assert len(TOP_DIMENSIONS) == 6


def test_sub_dimensions_count():
    assert len(ALL_SUB_DIM_KEYS) == 13


def test_sub_dimension_scores_valid():
    s = SubDimensionScores(score=3.5, sub_dimensions={"核心专业技能": 3.0, "工具与技术栈": 4.0})
    assert s.score == 3.5
    assert s.sub_dimensions["核心专业技能"] == 3.0


def test_sub_dimension_scores_out_of_range():
    with pytest.raises(ValueError):
        SubDimensionScores(score=10.5, sub_dimensions={"核心专业技能": 10.5})


def test_sub_dimension_scores_sub_out_of_range():
    with pytest.raises(ValueError):
        SubDimensionScores(score=3.0, sub_dimensions={"核心专业技能": 0.5})


def _make_full_dimensions() -> dict:
    return {
        dim: {"score": 3.0, "sub_dimensions": {sub: 3.0 for sub in subs}}
        for dim, subs in SUB_DIMENSIONS.items()
    }


def test_dimension_scoring_valid():
    ds = DimensionScoring(
        total_dim_score=3.0,
        dimensions=_make_full_dimensions(),
    )
    assert ds.profile_type == "candidate"
    assert len(ds.dimensions) == 6


def test_dimension_scoring_missing_dimension_raises():
    partial = {"专业技术能力": {"score": 3.0, "sub_dimensions": {"核心专业技能": 3.0, "工具与技术栈": 3.0}}}
    with pytest.raises(ValueError, match="Missing top dimensions"):
        DimensionScoring(total_dim_score=3.0, dimensions=partial)


def test_parsed_resume_with_dimension_scoring():
    data = {
        "basic_info": {"name": "张三"},
        "dimension_scoring": {
            "profile_type": "candidate",
            "total_dim_score": 3.4,
            "dimensions": _make_full_dimensions(),
        },
    }
    parsed = ParsedResume.model_validate(data)
    assert parsed.dimension_scoring is not None
    assert parsed.dimension_scoring.total_dim_score == 3.4
    assert len(parsed.dimension_scoring.dimensions) == 6


def test_parsed_resume_without_dimension_scoring():
    parsed = ParsedResume.model_validate({"basic_info": {"name": "test"}})
    assert parsed.dimension_scoring is None


def test_parsed_resume_validates_sample_llm_output():
    raw_json = """{
        "basic_info": {"name": "王五", "email": "wang@example.com"},
        "intention": {"target_position": ["前端开发"], "target_industry": ["互联网"]},
        "traits": {"personality_tags": [], "strengths": [], "values": [], "evidence": []},
        "practice": {"campus_experiences": [], "work_experiences": [], "projects": [], "competitions": []},
        "soft_skills": {"tags": ["团队协作"], "scored": {"团队协作": 80}, "evidence": {}},
        "hard_skills": {
            "tags": ["Vue", "TypeScript"], "scored": {"Vue": 75},
            "certificates": [], "languages": ["英语CET-4"]
        }
    }"""
    data = json.loads(raw_json)
    parsed = ParsedResume.model_validate(data)
    assert parsed.basic_info.name == "王五"
    assert "Vue" in parsed.hard_skills.tags
    assert parsed.dimension_scoring is None


class TestTenPointScale:
    """2026-10-25 十分制契约（设计稿 §2.3 + 评审 R4/R11）。

    这组断言是"量表切换"的护栏：量程、步长、缺证据 null、总分的派生规则，
    任何一条被改回去都会在这里炸。
    """

    def test_decimal_precision_enforced(self):
        # 5.5 合法；5.55 不是"精确到 0.1" → 必须拒
        assert SubDimensionScores(score=5.5, sub_dimensions={}).score == 5.5
        with pytest.raises(ValueError):
            SubDimensionScores(score=5.55, sub_dimensions={})

    def test_float_rounding_trap(self):
        """`6.3 * 10 % 1 != 0`（浮点残差）—— 校验必须用 round(x,1)，不能用取模。"""
        assert SubDimensionScores(score=6.3, sub_dimensions={"a": 6.3}).score == 6.3

    def test_missing_dimension_is_null_not_zero(self):
        dim = SubDimensionScores(score=None, sub_dimensions={})
        assert dim.score is None

    def test_null_top_with_scored_sub_is_rejected(self):
        with pytest.raises(ValueError, match="null"):
            SubDimensionScores(score=None, sub_dimensions={"核心专业技能": 6.0})

    def test_top_must_equal_sub_average(self):
        with pytest.raises(ValueError, match="平均"):
            SubDimensionScores(score=8.0, sub_dimensions={"a": 4.0, "b": 4.0})

    def test_total_is_derived_from_non_null_dims(self):
        dims = _make_full_dimensions()  # 六维全 3.0
        dims["成长潜力"] = None          # 一维缺证据 → 不参与平均
        ds = DimensionScoring(dimensions=dims)
        assert ds.total_dim_score == 3.0

    def test_all_null_has_no_total(self):
        """六维全缺失时 total 无定义（评审 R4）：None，而不是 0 或 1。"""
        dims = {dim: None for dim in SUB_DIMENSIONS}
        ds = DimensionScoring(dimensions=dims)
        assert ds.total_dim_score is None


class TestNullTolerance:
    """2026-11-16：经历类短文本字段允许模型给 null，契约层归一为空串。

    背景（ab_test 实测）：deepseek 在 `practice.work_experiences[].period` 上给 null，
    而字段声明是 `str` → `ParsedResume.model_validate()` 抛 ValidationError → 生产
    整份降级成空画像（P31「一条不合规 → 整单降级」）。这组用例钉住"单字段 null
    不再炸整份"，也钉住"归一后类型仍是 str"。
    """

    def test_work_experience_null_period_is_normalized(self):
        parsed = ParsedResume.model_validate(
            {
                "practice": {
                    "work_experiences": [
                        {"company": "某公司", "position": "实习", "period": None},
                        {
                            "company": None,
                            "position": None,
                            "period": None,
                            "description": None,
                        },
                    ]
                }
            }
        )
        works = parsed.practice.work_experiences
        assert works[0].period == ""
        assert works[1].period == ""
        assert works[1].company == ""
        assert isinstance(works[1].period, str)

    def test_all_experience_models_tolerate_null_strings(self):
        assert CampusExperience(
            org=None, role=None, period=None, description=None
        ).model_dump() == {
            "org": "",
            "role": "",
            "period": "",
            "description": "",
            "skills_used": [],
            "is_leadership": False,
        }
        assert WorkExperience(
            company=None, position=None, period=None, description=None
        ).model_dump() == {
            "company": "",
            "position": "",
            "period": "",
            "description": "",
            "achievements": [],
            "skills_used": [],
        }
        assert Project(
            name=None, role=None, period=None, description=None
        ).model_dump() == {
            "name": "",
            "role": "",
            "period": "",
            "description": "",
            "tech_stack": [],
            "achievements": [],
            "is_original": False,
        }
        assert Competition(name=None, award=None, period=None).model_dump() == {
            "name": "",
            "award": "",
            "period": "",
        }

    def test_null_period_no_longer_kills_whole_parse(self):
        """复刻 ab_test 的失败输入：多条目 period=None 仍能整份 validate 通过。"""
        raw = {
            "basic_info": {"name": "纪大钊", "degree": "本科"},
            "practice": {
                "work_experiences": [
                    {"company": "A", "period": None},
                    {"company": "B", "period": None},
                ],
                "projects": [{"name": "P", "period": None}],
                "competitions": [{"name": "C", "period": None}],
            },
        }
        parsed = ParsedResume.model_validate(raw)
        assert parsed.basic_info.name == "纪大钊"
        assert all(w.period == "" for w in parsed.practice.work_experiences)
        assert parsed.practice.projects[0].period == ""
        assert parsed.practice.competitions[0].period == ""


class TestEvidenceContract:
    """C 方案（2026-11-17）：证据池 + 证据引用的契约。

    护栏是"旧数据照常可读 + 新字段可缺省"：
    - 旧 parsed_data 没有 `evidence_pool` / `evidence_refs` → 默认空，不报错；
    - 证据条目容忍模型常见的 null 数组 / 漏 id（归一在服务层做）；
    - 引用闭合（"有分必有证据"）**不在 pydantic 层**，留给服务层带 id 报错。
    """

    def test_old_parsed_data_without_evidence_still_validates(self):
        old_shape = {
            "basic_info": {"name": "旧数据"},
            "practice": {"work_experiences": [{"company": "A", "period": "2023.01-2023.06"}]},
            "dimension_scoring": {
                "profile_type": "candidate",
                "total_dim_score": 6.0,
                "dimensions": {
                    dim: {"score": 6.0, "sub_dimensions": {}}
                    for dim in SUB_DIMENSIONS
                },
            },
        }
        parsed = ParsedResume.model_validate(old_shape)
        assert parsed.evidence_pool == []
        assert parsed.dimension_scoring is not None
        for block in parsed.dimension_scoring.dimensions.values():
            assert block is not None
            assert block.evidence_refs == []
            assert block.status == "ok"
            assert block.snippet is None and block.reason is None and block.model is None

    def test_evidence_item_defaults_and_roundtrip(self):
        parsed = ParsedResume.model_validate(
            {
                "evidence_pool": [
                    {
                        "id": "p1",
                        "type": "work",
                        "title": "后端实习",
                        "text": "独立开发订单模块并上线",
                        "skills": ["Java", "MySQL"],
                        "supports_dimensions": ["实践经验背景", "专业技术能力"],
                        "source_layer": "practice.work_experiences[0]",
                    }
                ],
                "dimension_scoring": {
                    "profile_type": "candidate",
                    "dimensions": {
                        dim: {"score": 6.0, "sub_dimensions": {}, "evidence_refs": ["p1"]}
                        for dim in SUB_DIMENSIONS
                    },
                },
            }
        )
        item = parsed.evidence_pool[0]
        assert item.id == "p1"
        assert item.source == "resume"  # 默认来源
        assert item.skills == ["Java", "MySQL"]

        dumped = parsed.model_dump()
        restored = ParsedResume.model_validate(dumped)
        assert restored.evidence_pool[0].id == "p1"
        assert restored.evidence_pool[0].supports_dimensions == [
            "实践经验背景",
            "专业技术能力",
        ]
        assert restored.dimension_scoring.dimensions["专业技术能力"].evidence_refs == ["p1"]

    def test_evidence_item_tolerates_model_sloppiness(self):
        """模型漏 id / 把数组写成 null / type 越界 → 契约层都不炸（服务层归一）。"""
        item = EvidenceItem.model_validate(
            {
                "id": None,
                "type": "weird_type",
                "title": None,
                "text": None,
                "skills": None,
                "supports_dimensions": None,
            }
        )
        assert item.id == ""
        assert item.type == "weird_type"  # 越界值留给 normalize_pool 归一
        assert item.title == "" and item.text == ""
        assert item.skills == [] and item.supports_dimensions == []

    def test_sub_dimension_evidence_fields_are_optional(self):
        dim = SubDimensionScores(score=6.0, evidence_refs=None)
        assert dim.evidence_refs == []
        assert dim.status == "ok"
        assert dim.snippet is None and dim.reason is None and dim.model is None

    def test_status_and_source_enums_reject_unknown(self):
        with pytest.raises(ValueError):
            SubDimensionScores(score=6.0, status="weird")
        with pytest.raises(ValueError):
            EvidenceItem(source="someone_else")

    def test_dimension_scoring_keeps_evidence_per_dimension(self):
        dims = {
            dim: {
                "score": 6.0,
                "sub_dimensions": {},
                "evidence_refs": ["p1", "p2"],
                "snippet": "摘句",
                "reason": "对照 6 分锚点",
                "status": "ok",
                "model": "deepseek",
            }
            for dim in SUB_DIMENSIONS
        }
        ds = DimensionScoring(dimensions=dims)
        assert ds.total_dim_score == 6.0
        block = ds.dimensions["专业技术能力"]
        assert block is not None
        assert block.evidence_refs == ["p1", "p2"]
        assert block.snippet == "摘句"
        assert block.model == "deepseek"
