"""岗位二级树第三步：匹配结果带「大类 › 细分」路径。"""

from __future__ import annotations

from types import SimpleNamespace

from app.core.matching.job_matcher import _tree_fields


def _family(fid: int, title: str, level: int = 2, parent_id: int | None = None):
    return SimpleNamespace(id=fid, title=title, level=level, parent_id=parent_id)


def _profile(pid: int, title: str, family_id: int | None = None, parent_id: int | None = None):
    return SimpleNamespace(id=pid, title=title, family_id=family_id, parent_id=parent_id)


def test_specialty_profile_gets_category_and_specialty_path():
    fam_map = {
        1: _family(1, "前端开发", level=1),
        10: _family(10, "Web前端", level=2, parent_id=1),
    }
    profile = _profile(100, "Web前端", family_id=10)
    fields = _tree_fields(profile, fam_map)
    assert fields["job_title"] == "Web前端"
    assert fields["category_title"] == "前端开发"
    assert fields["specialty_title"] == "Web前端"
    assert fields["path"] == ["前端开发", "Web前端"]


def test_specialty_title_follows_family_name():
    fam_map = {
        1: _family(1, "前端开发", level=1),
        10: _family(10, "Web前端", level=2, parent_id=1),
    }
    profile = _profile(101, "高级Vue前端工程师", family_id=10)
    fields = _tree_fields(profile, fam_map)
    assert fields["specialty_title"] == "Web前端"
    assert fields["path"] == ["前端开发", "Web前端"]


def test_profile_without_category_only_has_specialty():
    fam_map = {10: _family(10, "Web前端", level=2, parent_id=None)}
    profile = _profile(102, "Web前端", family_id=10)
    fields = _tree_fields(profile, fam_map)
    assert fields["category_title"] is None
    assert fields["specialty_title"] == "Web前端"
    assert fields["path"] == ["Web前端"]


def test_parent_id_fallback_and_unlinked_profile():
    fam_map = {}
    profile = _profile(103, "运营主管", family_id=None, parent_id=5)
    fields = _tree_fields(profile, fam_map, {5: "运营大类"})
    assert fields["category_title"] == "运营大类"
    assert fields["path"] == ["运营大类", "运营主管"]

    legacy = _profile(104, "会计")
    legacy_fields = _tree_fields(legacy, fam_map)
    assert legacy_fields["category_title"] is None
    assert legacy_fields["path"] == ["会计"]

    assert _tree_fields(None, fam_map)["path"] == []
