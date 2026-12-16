"""岗位二级树（2026-12-16）：树汇总纯函数 + 挂靠校验。

不依赖 Postgres：树汇总用轻量行对象测，挂靠校验用假 session（只实现 get/flush）。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from app.domain.services.job_tree_service import (
    UNASSIGNED_TITLE,
    _unique_category_title,
    build_family_tree,
    set_family_parent,
)


def _family(fid: int, title: str, **kw) -> SimpleNamespace:
    base = dict(
        id=fid,
        industry_code="it",
        title=title,
        title_key=title.lower(),
        aliases=[],
        level=2,
        parent_id=None,
        status="approved",
        sample_target=5,
        priority=100,
        is_active=True,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_tree_groups_specialties_under_categories():
    rows = [
        _family(1, "前端开发", level=1),
        _family(2, "后端开发", level=1),
        _family(10, "Web前端", parent_id=1, priority=20),
        _family(11, "小程序前端", parent_id=1, priority=10),
        _family(12, "Java后端", parent_id=2),
    ]
    tree = build_family_tree(rows, industry_code="it")
    assert [n["title"] for n in tree] == ["前端开发", "后端开发"]
    fe = tree[0]
    assert fe["level"] == 1 and fe["child_count"] == 2
    # 按 priority 排序：小程序前端(10) 在 Web前端(20) 前
    assert [c["title"] for c in fe["children"]] == ["小程序前端", "Web前端"]
    assert all(c["parent_id"] == 1 for c in fe["children"])
    assert tree[1]["children"][0]["title"] == "Java后端"


def test_flat_families_land_in_unassigned_not_lost():
    rows = [
        _family(10, "Web前端"),
        _family(11, "会计"),
        _family(1, "前端开发", level=1),
        _family(12, "Web前端2", parent_id=1),
    ]
    tree = build_family_tree(rows, industry_code="it")
    assert [n["title"] for n in tree] == ["前端开发", UNASSIGNED_TITLE]
    unassigned = tree[-1]
    assert unassigned["is_virtual"] is True
    assert unassigned["id"] is None
    assert [c["title"] for c in unassigned["children"]] == ["Web前端", "会计"]


def test_orphan_specialty_with_missing_parent_goes_to_unassigned():
    rows = [
        _family(10, "Web前端", parent_id=999),  # 父不存在（可能被删）
        _family(11, "会计", parent_id=10),  # 挂到了另一个细分（非法层级）也当未归类
    ]
    tree = build_family_tree(rows, industry_code="it")
    assert len(tree) == 1 and tree[0]["is_virtual"] is True
    assert {c["title"] for c in tree[0]["children"]} == {"Web前端", "会计"}


def test_profile_count_prefers_family_id_and_falls_back_to_title_or_alias():
    rows = [
        _family(1, "前端开发", level=1),
        _family(10, "Web前端", title_key="web前端", aliases=["网页前端"], parent_id=1),
        _family(11, "小程序前端", title_key="小程序前端", parent_id=1),
        _family(12, "会计", title_key="会计"),
    ]
    by_family = {10: 2}
    by_key = {"网页前端": 3, "小程序前端": 5, "会计": 1}
    tree = build_family_tree(
        rows, counts_by_family=by_family, counts_by_key=by_key, industry_code="it"
    )
    fe = tree[0]
    counts = {c["title"]: c["profile_count"] for c in fe["children"]}
    # 有 family_id 计数的优先用它（2），不能把 title/alias 的 3 再叠上去
    assert counts["Web前端"] == 2
    assert counts["小程序前端"] == 5
    unassigned = tree[1]
    assert unassigned["children"][0]["profile_count"] == 1


def test_empty_input_returns_empty_tree():
    assert build_family_tree([], industry_code="it") == []


class _FakeSession:
    def __init__(self, rows):
        self.rows = {r.id: r for r in rows}
        self.flushed = 0

    async def get(self, _model, pk):
        return self.rows.get(pk)

    async def flush(self):
        self.flushed += 1


def test_set_family_parent_hangs_and_detaches():
    category = _family(1, "前端开发", level=1)
    child = _family(10, "Web前端")
    session = _FakeSession([category, child])

    row = asyncio.run(set_family_parent(session, 10, 1))
    assert row.parent_id == 1
    assert session.flushed == 1

    row = asyncio.run(set_family_parent(session, 10, None))
    assert row.parent_id is None


@pytest.mark.parametrize(
    ("child_kw", "parent_id", "message"),
    [
        ({}, 10, "不能把岗位族挂到自己下面"),
        ({}, 999, "目标大类不存在"),
        ({"level": 1}, 1, "大类不能再挂到大类下面"),
        ({}, 11, "只能挂到「大类」下面"),
    ],
)
def test_set_family_parent_rejects_bad_targets(child_kw, parent_id, message):
    category = _family(1, "前端开发", level=1)
    other_child = _family(11, "Java后端")
    child = _family(10, "Web前端", **child_kw)
    session = _FakeSession([category, other_child, child])
    with pytest.raises(ValueError, match=message):
        asyncio.run(set_family_parent(session, 10, parent_id))


def test_set_family_parent_rejects_cross_industry():
    category = _family(1, "前端开发", level=1, industry_code="finance")
    child = _family(10, "Web前端", industry_code="it")
    session = _FakeSession([category, child])
    with pytest.raises(ValueError, match="跨行业"):
        asyncio.run(set_family_parent(session, 10, 1))


def test_category_title_renames_when_colliding_with_specialty():
    # 不撞就原样用
    assert _unique_category_title("技术研发", set()) == ("技术研发", "技术研发")
    # 「技术研发」已经是细分岗位族 → 大类换后缀，不覆盖细分
    assert _unique_category_title("技术研发", {"技术研发"}) == ("技术研发大类", "技术研发大类")
    # 第一个后缀也撞了 → 用下一个
    assert _unique_category_title("技术研发", {"技术研发", "技术研发大类"}) == (
        "技术研发方向",
        "技术研发方向",
    )
    # 后缀全撞 → 放弃该组（留在未归类），不抛错不伪造
    taken = {"技术研发", "技术研发大类", "技术研发方向", "技术研发类"}
    assert _unique_category_title("技术研发", taken) is None
