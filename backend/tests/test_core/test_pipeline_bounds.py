"""采集→筛选→清洗→抽取 链路的边界与兜底（2026-12-15 审计）。

覆盖五处"边界不合理 / 缺兜底"的修复：
1. 采集闸门阈值必须读配置，不能再写死 40/60；
2. 模糊去重只比对最近窗口（O(n²) → O(n·W)）；
3. 抽取并发限流且保持行顺序、单行失败不拖垮整批；
4. 画像阶段同样限流 + 单行失败只计失败；
5. 审批入库分批（见 `test_review_jobs.py` 之外的 DB 测试，这里覆盖纯逻辑部分）。
"""

from __future__ import annotations

import asyncio
import importlib
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from app.config import get_settings
from app.core.job_agent.collect.gates import screen
from app.core.job_agent.collect.types import RawJobRow
from app.core.job_agent.graphs.import_pipeline import node_extract, node_portrait

#: 用 importlib 取真正的模块对象：`tools/__init__.py` 把同名工具再导出了一次，
#: 直接 `import ... as x` / `from tools import dedup` 会拿到 StructuredTool 而不是模块。
dedup_module = importlib.import_module("app.core.job_agent.tools.dedup")
deduplicate_jobs = dedup_module.deduplicate_jobs
extractor_module = importlib.import_module("app.core.job_agent.tools.job_extractor")
portrait_module = importlib.import_module("app.core.job_agent.tools.portrait_builder")


def _row(description: str = "描述" * 30, title: str = "Python 后端开发实习生") -> RawJobRow:
    return RawJobRow(
        title=title,
        source_url="https://www.shixiseng.com/intern/inn_x",
        source_domain="www.shixiseng.com",
        description=description,
    )


class TestScreenReadsConfiguredThresholds:
    """闸门阈值必须来自配置，否则管理端改配置等于没改。"""

    def test_min_description_chars_comes_from_settings(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "collect_min_description_chars", 500, raising=False)

        ok, code, reason = screen(_row(description="只有四十来个字的岗位描述" * 3))

        assert not ok
        assert code == "desc_too_short"
        assert "500" in (reason or "")

    def test_min_description_chars_can_be_relaxed(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "collect_min_description_chars", 10, raising=False)

        ok, code, _ = screen(_row(description="够十个字就行，这里明显够"))

        assert ok, code

    def test_title_max_chars_comes_from_settings(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "collect_title_max_chars", 8, raising=False)

        ok, code, reason = screen(_row(title="Python 后端开发工程师"))

        assert not ok
        assert code == "title_too_long"
        assert "8" in (reason or "")

    def test_explicit_arguments_still_win(self):
        """显式传参（脚本/测试要固定口径时）不被配置覆盖。"""
        ok, _, _ = screen(_row(description="短"), min_description_chars=1)

        assert ok


class TestDedupFuzzyWindow:
    """模糊去重只看最近窗口：超出窗口的历史行不再参与比对。"""

    def _filler(self, count: int = 350) -> list[dict]:
        return [
            {"title": "Python 后端开发工程师", "company": f"公司{i}", "city": "北京"}
            for i in range(count)
        ]

    def test_only_recent_window_participates(self):
        rows = self._filler(350)
        # 与第一行（已在窗口外）近似：以前会被模糊判重，现在保留
        rows.append({"title": "Python 后端开发工程师岗", "company": "公司0", "city": "北京"})
        # 与"刚被保留的那一行"近似：在窗口内，必须判重
        rows.append({"title": "Python 后端开发工程师岗位", "company": "公司0", "city": "北京"})

        # deduplicate_jobs 本身是 langchain tool，只能走 ainvoke
        result = asyncio.run(deduplicate_jobs.ainvoke({"rows": rows}))

        titles = [row["title"] for row in result["deduped_rows"]]
        assert "Python 后端开发工程师岗" in titles
        assert "Python 后端开发工程师岗位" not in titles
        assert result["fuzzy_dedup_count"] == 1
        assert result["title_company_dedup_count"] == 0
        assert result["total"] == 351

    def test_window_is_bounded(self):
        assert dedup_module._MAX_FUZZY_WINDOW == 300


class _FakeExtractor:
    """记录并发峰值与调用顺序的假抽取器。"""

    def __init__(self, fail_on: str | None = None, delay: float = 0.01) -> None:
        self.active = 0
        self.peak = 0
        self.order: list[str] = []
        self.fail_on = fail_on
        self.delay = delay

    async def ainvoke(self, payload: dict) -> dict:
        text = payload["job_text"]
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(self.delay)
            if self.fail_on and self.fail_on in text:
                raise RuntimeError("模型返回 429")
            self.order.append(text)
            return {"extracted_from": text}
        finally:
            self.active -= 1


class TestExtractBounds:
    def _state(self, count: int, fail_title: str | None = None) -> dict:
        rows = [{"title": f"岗位{i}", "company": "A"} for i in range(count)]
        if fail_title:
            rows.append({"title": fail_title, "company": "A"})
        return {"passed_rows": rows}

    def test_concurrency_is_capped_and_order_kept(self, monkeypatch):
        fake = _FakeExtractor()
        monkeypatch.setattr(extractor_module, "job_extractor", fake)
        monkeypatch.setattr(get_settings(), "import_extract_concurrency", 2, raising=False)

        state = self._state(6)
        out = asyncio.run(node_extract(state))

        assert fake.peak <= 2, f"并发峰值应 ≤2，实际 {fake.peak}"
        assert [row["extracted_from"] for row in out["extracted_rows"]] == [
            f"title: 岗位{i}\ncompany: A" for i in range(6)
        ]
        assert out["status"] == "extracted"

    def test_single_row_failure_does_not_break_batch(self, monkeypatch):
        fake = _FakeExtractor(fail_on="岗位2")
        monkeypatch.setattr(extractor_module, "job_extractor", fake)

        out = asyncio.run(node_extract(self._state(4)))

        rows = out["extracted_rows"]
        assert rows[2] == {}, "失败行按空提取继续，不能整批中断"
        assert all(rows[i] for i in (0, 1, 3))
        assert len(rows) == 4

    def test_empty_batch_returns_immediately(self):
        out = asyncio.run(node_extract({"passed_rows": []}))

        assert out["extracted_rows"] == []
        assert out["status"] == "extracted"


class _FakePortrait:
    def __init__(self, fail_on: str | None = None) -> None:
        self.fail_on = fail_on
        self.active = 0
        self.peak = 0

    async def ainvoke(self, payload: dict) -> dict:
        data = json.loads(payload["job_data"])
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(0.01)
            if self.fail_on and self.fail_on == data.get("title"):
                raise RuntimeError("画像服务超时")
            return {"five_dimensions": {}, "career_paths": [], "portrait_ok": True}
        finally:
            self.active -= 1


class TestPortraitBounds:
    def test_running_parallel_but_capped(self, monkeypatch):
        fake = _FakePortrait()
        monkeypatch.setattr(portrait_module, "portrait_builder", fake)
        monkeypatch.setattr(get_settings(), "import_extract_concurrency", 2, raising=False)

        state = {"passed_rows": [{"title": f"岗位{i}"} for i in range(6)]}
        out = asyncio.run(node_portrait(state))

        assert fake.peak <= 2
        assert out["portrait_stats"]["ok"] == 6
        assert out["portrait_stats"]["failed"] == 0
        assert len(out["portrait_rows"]) == 6

    def test_one_failure_is_reported_and_shape_kept(self, monkeypatch):
        fake = _FakePortrait(fail_on="岗位1")
        monkeypatch.setattr(portrait_module, "portrait_builder", fake)

        state = {"passed_rows": [{"title": f"岗位{i}"} for i in range(3)]}
        out = asyncio.run(node_portrait(state))

        assert out["portrait_stats"]["failed"] == 1
        assert out["portrait_stats"]["ok"] == 2
        assert out["portrait_stats"]["errors"]
        assert out["portrait_rows"][1]["portrait_ok"] is False
        assert len(out["portrait_rows"]) == 3

    def test_skip_portrait_still_short_circuits(self):
        out = asyncio.run(node_portrait({"passed_rows": [], "skip_portrait": True}))

        assert out["portrait_stats"]["skipped"] is True
        assert out["status"] == "completed"


def test_import_concurrency_setting_is_positive():
    """并发配置的边界：小于 1 的配置按 1 处理（由 node 内 max(1, ...) 保证）。"""
    settings = get_settings()

    assert int(settings.import_extract_concurrency) >= 1
    assert int(settings.collect_review_batch_size) >= 1


def _staging_row(index: int) -> SimpleNamespace:
    return SimpleNamespace(
        id=1000 + index,
        task_id=7,
        status="staged",
        title=f"Python 后端开发工程师{index}",
        company="某公司",
        city="北京",
        salary="8-12K",
        industry="互联网",
        industry_code="I01",
        description="岗位描述" * 20,
        requirements="任职要求" * 10,
        source_url=f"https://www.shixiseng.com/intern/inn_{index}",
        source_domain="www.shixiseng.com",
        posted_at=None,
        salary_min_monthly=8000,
        salary_max_monthly=12000,
        employment_type="实习",
        quality_grade=None,
        reject_code=None,
        reject_reason=None,
    )


class _FakeSession:
    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self.rows = rows
        self.flushes = 0

    async def execute(self, _stmt):
        result = MagicMock()
        result.scalars.return_value = self.rows
        return result

    async def flush(self) -> None:
        self.flushes += 1


class TestApproveStagingBatches:
    """审批入库必须分批：一批失败只污染这一批，前面的照常落库。"""

    def _patch_pipeline(self, monkeypatch, collect_service, fail_chunk: int | None = None):
        calls: list[int] = []

        async def fake_pipeline(payloads, **_kwargs):
            calls.append(len(payloads))
            if fail_chunk is not None and len(calls) - 1 == fail_chunk:
                raise RuntimeError("LLM 超时")
            return {"persist_stats": {"raw_written": len(payloads)}}

        async def fake_aggregate(_session, **_kwargs):
            return {"ok": 1}

        async def fake_close(_session, _task_ids):
            return []

        monkeypatch.setattr(collect_service, "run_rows_pipeline", fake_pipeline)
        monkeypatch.setattr(collect_service, "aggregate_roles", fake_aggregate)
        monkeypatch.setattr(collect_service, "close_review_if_done", fake_close)
        return calls

    def test_rows_are_split_into_batches(self, monkeypatch):
        from app.domain.services import collect_service

        calls = self._patch_pipeline(monkeypatch, collect_service)
        rows = [_staging_row(i) for i in range(30)]
        session = _FakeSession(rows)

        stats = asyncio.run(
            collect_service.approve_staging(session, [row.id for row in rows], manual=True)
        )

        assert calls == [25, 5], f"应按 25 条一批切分，实际 {calls}"
        assert stats["accepted"] == 30
        assert stats["raw_written"] == 30
        assert {row.status for row in rows} == {"accepted"}
        assert session.flushes >= 2, "每批都要落一次，不能攒到最后"

    def test_failed_batch_leaves_others_accepted(self, monkeypatch):
        from app.domain.services import collect_service

        self._patch_pipeline(monkeypatch, collect_service, fail_chunk=1)
        rows = [_staging_row(i) for i in range(30)]
        session = _FakeSession(rows)

        stats = asyncio.run(
            collect_service.approve_staging(session, [row.id for row in rows], manual=True)
        )

        assert stats["accepted"] == 25
        assert stats["rejected"] == 5
        assert all(row.status == "accepted" for row in rows[:25])
        assert all(row.reject_code == "pipeline_failed" for row in rows[25:])

    def test_batch_size_comes_from_settings(self, monkeypatch):
        from app.domain.services import collect_service

        calls = self._patch_pipeline(monkeypatch, collect_service)
        monkeypatch.setattr(get_settings(), "collect_review_batch_size", 10, raising=False)
        rows = [_staging_row(i) for i in range(25)]
        session = _FakeSession(rows)

        asyncio.run(collect_service.approve_staging(session, [row.id for row in rows], manual=True))

        assert calls == [10, 10, 5]

    def test_non_it_jobs_are_not_rejected_any_more(self, monkeypatch):
        """全行业：自动挡也不按"像不像计算机岗"拒收，会计照样走管线入库。"""
        from app.domain.services import collect_service

        calls = self._patch_pipeline(monkeypatch, collect_service)
        row = _staging_row(0)
        row.title = "会计"
        session = _FakeSession([row])

        stats = asyncio.run(collect_service.approve_staging(session, [row.id]))

        assert calls == [1]
        assert stats["accepted"] == 1
        assert stats["flagged"] == 0
        assert row.status == "accepted"
        assert row.reject_code is None


pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")
