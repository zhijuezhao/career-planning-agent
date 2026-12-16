"""岗位二级树第二步：大类汇总画像（由子细分画像确定性汇总，不调 LLM）。"""

from __future__ import annotations

from app.domain.services.job_category_service import CATEGORY_ROLLUP_VERSION, summarize_category


def _profile(**kw):
    base = {
        "id": 1,
        "title": "Web前端",
        "title_key": "web前端",
        "level": "初级",
        "industry": "互联网",
        "hard_skills": {"tags": [], "bonus_tags": []},
        "salary_range": None,
        "salary_stats": None,
        "education_requirement": None,
        "summary": None,
        "aggregate_card": {},
    }
    base.update(kw)
    return base


def test_summarize_unions_skills_and_salary_and_directions():
    p1 = _profile(
        id=1,
        title="Web前端",
        title_key="web前端",
        level="初级",
        hard_skills={"tags": ["HTML", "CSS", "Vue"], "bonus_tags": ["TypeScript"]},
        salary_range="8000-12000",
        education_requirement="大专",
        aggregate_card={"core_skills": ["Vue", "JavaScript"], "posting_count": 5},
    )
    p2 = _profile(
        id=2,
        title="小程序前端",
        title_key="小程序前端",
        level="不限",
        hard_skills={"tags": ["JavaScript", "小程序"]},
        salary_range="9000-14000",
        education_requirement="本科",
        aggregate_card={"posting_count": 6},
    )
    summary = summarize_category("前端开发", [p1, p2])

    assert summary["title"] == "前端开发"
    assert summary["industry"] == "互联网"
    tags = summary["hard_skills"]["tags"]
    # JavaScript 出现在两份画像里 → 排第一；同一份里重复写的 Vue 只算一次
    assert tags[0] == "JavaScript"
    assert tags.count("Vue") == 1
    assert "HTML" in tags and "小程序" in tags
    # 加分技能里与核心重复的 TypeScript 不会混进来（TypeScript 不在核心，保留）
    assert summary["hard_skills"]["bonus_tags"] == ["TypeScript"]
    assert summary["hard_skills"]["source"] == "category_rollup"
    assert summary["hard_skills"]["directions"] == 2

    # 薪资：包络 8000-14000；中位区间 (8000+9000)/2=8500 ~ (12000+14000)/2=13000
    assert summary["salary_stats"]["envelope"] == "8000-14000"
    assert summary["salary_stats"]["median"] == "8500-13000"
    assert summary["salary_range"] == "8500-13000"

    card = summary["aggregate_card"]
    assert card["rollup"] is True
    assert card["prompt_version"] == CATEGORY_ROLLUP_VERSION
    assert card["posting_count"] == 11
    assert {d["title"] for d in card["directions"]} == {"Web前端", "小程序前端"}
    assert sorted(card["job_profile_ids"]) == [1, 2]
    assert "覆盖 2 个细分方向" in summary["summary"]
    assert "前端开发" in summary["summary"]


def test_same_family_levels_merge_into_one_direction():
    p1 = _profile(id=1, title="Web前端", title_key="web前端", level="初级")
    p2 = _profile(id=2, title="Web前端", title_key="web前端", level="中级")
    summary = summarize_category("前端开发", [p1, p2])
    directions = summary["aggregate_card"]["directions"]
    assert len(directions) == 1
    assert directions[0]["levels"] == ["初级", "中级"]
    assert sorted(directions[0]["profile_ids"]) == [1, 2]


def test_duplicate_profile_ignored_and_empty_children_safe():
    p1 = _profile(id=1, hard_skills=["Python"])
    summary = summarize_category("后端", [p1, p1])
    assert summary["salary_range"] is None
    assert summary["education_requirement"] is None
    assert summary["aggregate_card"]["posting_count"] == 0
    assert summary["hard_skills"]["tags"] == ["Python"]
    assert len(summary["source_data_ids"]["children"]) == 1

    empty = summarize_category("空大类", [])
    assert empty["aggregate_card"]["directions"] == []
    assert empty["salary_range"] is None
    assert "由 0 份细分画像汇总" in empty["summary"]
