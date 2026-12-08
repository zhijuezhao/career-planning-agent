"""画像完整性闸门的纯函数测试（Step 13，2026-10-26）。

闸门是"缺维拦截"的唯一真相：接口、快照 422、前端提示都要读同一份判定，
所以这里把所有分支钉死 —— 尤其"缺证据"与"低分"必须分开（不能把缺失当 0 分）。
"""

from __future__ import annotations

import pytest
from app.core.dimensions.rubrics import DIMENSION_ORDER
from app.domain.services.portrait_gate import (
    DECLARED_ABSENT_KEY,
    declared_absent,
    evaluate,
    flat_scores,
    merge_declared_absent,
)


def _full_form() -> dict:
    """六维都有分的表单（十分制合法值）。"""
    return {
        "six_dim_scores": {dim: 6.0 for dim in DIMENSION_ORDER},
        "dimension_scoring": {"dimensions": {dim: {"score": 6.0} for dim in DIMENSION_ORDER}},
    }


class TestFlatScores:
    def test_reads_flat_scores(self):
        form = {"six_dim_scores": {"专业技术能力": 6.5}}
        assert flat_scores(form) == {"专业技术能力": 6.5}

    def test_falls_back_to_nested_scoring(self):
        form = {"dimension_scoring": {"dimensions": {"成长潜力": {"score": 7.2}}}}
        assert flat_scores(form) == {"成长潜力": 7.2}

    def test_flat_wins_over_nested(self):
        form = {
            "six_dim_scores": {"成长潜力": 8.0},
            "dimension_scoring": {"dimensions": {"成长潜力": {"score": 5.0}}},
        }
        assert flat_scores(form) == {"成长潜力": 8.0}

    def test_out_of_range_or_null_is_not_a_score(self):
        """十分制：0 / 11 / None / 字符串都不是分数 —— 不能悄悄当 0 分。"""
        form = {"six_dim_scores": {"专业技术能力": 0, "成长潜力": 11, "通用软素质": None, "职业匹配度": "6"}}
        assert flat_scores(form) == {}

    def test_null_top_is_ignored_even_if_present(self):
        form = {"dimension_scoring": {"dimensions": {"成长潜力": {"score": None}}}}
        assert flat_scores(form) == {}


class TestEvaluate:
    def test_complete_when_all_six_scored(self):
        status = evaluate(_full_form())
        assert status.complete
        assert status.missing == []
        assert not status.blank

    def test_missing_when_some_dimension_absent(self):
        form = _full_form()
        form["six_dim_scores"].pop("通用软素质")
        form["dimension_scoring"]["dimensions"].pop("通用软素质")
        status = evaluate(form)
        assert not status.complete
        assert status.missing == ["通用软素质"]

    def test_blank_when_nothing_scored_and_nothing_declared(self):
        status = evaluate({})
        assert status.blank
        assert status.missing == list(DIMENSION_ORDER)

    def test_declared_absent_counts_as_answered(self):
        """用户勾了"暂时没有"是**有效回答** —— 允许入库，但该维不参与匹配。"""
        form = dict(_full_form())
        form[DECLARED_ABSENT_KEY] = ["通用软素质"]
        form["six_dim_scores"].pop("通用软素质")
        status = evaluate(form)
        assert status.complete
        assert status.declared_absent == ["通用软素质"]
        assert not status.blank

    def test_scored_wins_over_declared_absent(self):
        """既声明没有、又有分（用户后来补上了）→ 算有分，不该再算"没有"。"""
        form = dict(_full_form())
        form[DECLARED_ABSENT_KEY] = ["成长潜力"]
        status = evaluate(form)
        assert "成长潜力" in status.scored
        assert status.declared_absent == ["成长潜力"]  # 声明保留，但 complete 仍为 True


class TestDeclaredAbsent:
    def test_ignores_unknown_dimensions(self):
        assert declared_absent({DECLARED_ABSENT_KEY: ["不存在的维度", "成长潜力"]}) == ["成长潜力"]

    def test_tolerates_bad_shape(self):
        assert declared_absent({DECLARED_ABSENT_KEY: "成长潜力"}) == []
        assert declared_absent(None) == []

    def test_merge_is_idempotent(self):
        form = merge_declared_absent({}, ["成长潜力", "通用软素质"])
        again = merge_declared_absent(form, ["成长潜力"])
        assert again[DECLARED_ABSENT_KEY] == ["成长潜力", "通用软素质"]

    def test_merge_does_not_mutate_input(self):
        original = {}
        merge_declared_absent(original, ["成长潜力"])
        assert original == {}


@pytest.mark.parametrize("dim", list(DIMENSION_ORDER))
def test_every_dimension_can_be_the_only_missing_one(dim):
    form = _full_form()
    form["six_dim_scores"].pop(dim)
    form["dimension_scoring"]["dimensions"].pop(dim)
    assert evaluate(form).missing == [dim]
