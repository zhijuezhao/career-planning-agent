"""快照证据池稳定化单测（C 方案 S11，2026-11-18）。"""

from __future__ import annotations

from app.domain.services.snapshot_service import _stable_evidence_pool


def test_natural_order_p2_before_p10():
    pool = _stable_evidence_pool(
        {"evidence_pool": [{"id": "p10"}, {"id": "p2"}, {"id": "p1"}]}
    )
    assert [item["id"] for item in pool] == ["p1", "p2", "p10"]


def test_supplement_ids_after_numbered_ids():
    pool = _stable_evidence_pool(
        {
            "evidence_pool": [
                {"id": "supp:成长潜力:1"},
                {"id": "p2"},
                {"id": "a-user-item"},
            ]
        }
    )
    assert [item["id"] for item in pool] == ["p2", "a-user-item", "supp:成长潜力:1"]


def test_missing_or_invalid_pool_returns_empty():
    assert _stable_evidence_pool({}) == []
    assert _stable_evidence_pool({"evidence_pool": None}) == []
    assert _stable_evidence_pool({"evidence_pool": "not-a-list"}) == []


def test_non_dict_items_are_dropped():
    pool = _stable_evidence_pool({"evidence_pool": [{"id": "p1"}, "bad", None]})
    assert [item["id"] for item in pool] == ["p1"]
