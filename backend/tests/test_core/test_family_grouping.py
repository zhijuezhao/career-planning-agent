"""岗位二级树第二步：招聘按细分岗位族归口分组 + 缺口补采目标保留归属。"""

from __future__ import annotations

from types import SimpleNamespace

from app.core.job_agent.aggregate import display_title, group_raw_rows
from app.core.job_agent.family_match import (
    build_family_index,
    family_for_row,
    group_family_id,
    resolve_family,
)
from app.domain.services.profile_quota_service import build_fill_targets


def _family(fid: int, title: str, title_key: str, *, aliases=None, level=2, parent_id=1):
    return SimpleNamespace(
        id=fid,
        title=title,
        title_key=title_key,
        aliases=aliases or [],
        level=level,
        parent_id=parent_id,
        industry_code="it",
    )


def _index():
    return build_family_index(
        [
            _family(1, "前端开发", "前端开发", level=1, parent_id=None),
            _family(10, "Web前端", "web前端", aliases=["网页前端", "H5开发"]),
            _family(11, "小程序前端", "小程序前端", aliases=["微信小程序开发"]),
        ]
    )


def test_index_skips_categories_and_resolves_title_and_alias():
    index = _index()
    assert 1 not in index["by_id"]  # 大类只是文件夹，不参与招聘归口
    assert resolve_family("web前端", index)["id"] == 10
    assert resolve_family("网页前端", index)["id"] == 10
    assert resolve_family("H5开发", index)["id"] == 10
    assert resolve_family("微信小程序开发", index)["id"] == 11
    assert resolve_family("会计", index) is None
    assert resolve_family("", index) is None


def test_loose_match_respects_ascii_word_boundary():
    index = build_family_index(
        [
            _family(20, "Java", "java"),
            _family(21, "前端开发", "前端开发"),
        ]
    )
    # 长写法可以归到族里
    assert resolve_family("高级前端开发工程师", index)["id"] == 21
    assert resolve_family("Java开发工程师", index)["id"] == 20
    # 英文单词不能被从中间截断：JavaScript ≠ Java
    assert resolve_family("JavaScript开发工程师", index) is None


def test_family_for_row_prefers_family_id_then_title():
    index = _index()
    # 行上带了 family_id：哪怕标题里看不出族名，也归这个族
    assert family_for_row({"title": "高级前端工程师", "family_id": 11}, index)["id"] == 11
    # 行上没带 family_id：按名称/别名找
    assert family_for_row({"title": "H5开发"}, index)["id"] == 10
    # 不认识的 family_id 且标题也不认识 → 不归口
    assert family_for_row({"title": "会计", "family_id": 999}, index) is None


def test_variant_titles_and_aliases_collapse_into_one_family_group():
    index = _index()
    rows = [
        {"title": "Web前端开发工程师"},
        {"title": "web前端"},
        {"title": "网页前端"},
        {"title": "小程序前端"},
        {"title": "会计"},
    ]
    groups = group_raw_rows(rows, family_index=index)
    web_key = ("web前端", "不限")
    assert web_key in groups
    assert len(groups[web_key]) == 3  # 三种写法凑同一组 5 条里的 3 条
    assert all(row["_family_id"] == 10 for row in groups[web_key])
    assert display_title(groups[web_key]) == "Web前端"  # 画像标题跟着族名走
    assert group_family_id(groups[web_key]) == 10
    assert len(groups[("小程序前端", "不限")]) == 1
    # 没命中任何一个族的，仍按原岗位名分组（旧行为不丢）
    assert ("会计", "不限") in groups
    assert group_family_id(groups[("会计", "不限")]) is None


def test_family_grouping_works_for_rows_with_family_id_even_odd_title():
    index = _index()
    rows = [{"title": "Vue 高级前端", "family_id": 10}, {"title": "另一个叫法", "family_id": 10}]
    groups = group_raw_rows(rows, family_index=index)
    assert list(groups.keys()) == [("web前端", "不限")]
    assert len(groups[("web前端", "不限")]) == 2
    assert display_title(groups[("web前端", "不限")]) == "Web前端"


def test_titles_filter_matches_raw_title_or_family_title():
    index = _index()
    rows = [{"title": "网页前端"}, {"title": "小程序前端"}, {"title": "会计"}]
    # 按原始写法过滤：别名写法也能落到族组里
    by_raw = group_raw_rows(rows, titles={"网页前端"}, family_index=index)
    assert list(by_raw.keys()) == [("web前端", "不限")]
    # 按族名过滤
    by_family = group_raw_rows(rows, titles={"小程序前端"}, family_index=index)
    assert list(by_family.keys()) == [("小程序前端", "不限")]
    # 不相关的全被过滤掉
    assert group_raw_rows(rows, titles={"护士"}, family_index=index) == {}


def test_without_family_index_behaviour_unchanged():
    rows = [{"title": "Web前端开发工程师"}, {"title": "web前端"}]
    groups = group_raw_rows(rows)
    assert ("web前端开发工程师", "不限") in groups
    assert ("web前端", "不限") in groups


def test_build_fill_targets_keeps_family_id_and_aliases():
    report = {
        "groups": [
            {
                "title_key": "web前端",
                "title": "Web前端",
                "have": 3,
                "need": 2,
                "family_id": 10,
                "aliases": ["网页前端"],
            },
            {"title_key": "会计", "title": "会计", "have": 0, "need": 5, "family_id": None, "aliases": []},
        ]
    }
    targets = build_fill_targets(report, task_id=7, industry_code="it", city="广州")
    by_title = {t.title: t for t in targets}
    assert by_title["Web前端"].family_id == 10
    assert by_title["Web前端"].aliases == ["网页前端"]
    assert by_title["Web前端"].max_items == 6  # need 2 × multiplier 3
    assert by_title["会计"].family_id is None
