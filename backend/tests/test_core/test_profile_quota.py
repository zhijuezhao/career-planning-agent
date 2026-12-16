"""画像配额与补采目标（2026-12-16「自动凑够五条，不要空着」）。

测的是闭环的「算账」这一半：池子里有几条、还差几条、差的那几条该去哪个关键词抓。
真正的抓取由 `JobCollectWorkflow` 负责，这里用空会话（库里 0 条）只喂暂存行，
避免依赖 Postgres。

关键断言是**能区分对错的**：
- 3 条 → 差 2 条（不是 5 条，也不是 0 条）；
- 5 条 → 差 0、不再生成补采目标（凑满就收手，不然会一直重复采）；
- 要 3 条实际按 3×系数 去抓（1:1 去抓必然被闸门/去重吃掉一部分）。
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import app.core.job_agent.workflows.job_collect as job_collect_module
from app.core.job_agent.workflows.job_collect import JobCollectWorkflow
from app.domain.services.profile_quota_service import (
    build_fill_targets,
    shortage_report,
    staging_row_to_pool_row,
)


class _EmptyResult:
    def scalars(self):
        return self

    def all(self):
        return []


class _EmptySession:
    """库里一条 raw 都没有；只验证"暂存行参与计数"的逻辑。"""

    async def execute(self, *_args, **_kwargs):
        return _EmptyResult()


def _posting(title: str = "会计") -> dict:
    return {
        "title": title,
        "company": "某某财务咨询有限公司",
        "city": "张家口",
        "salary": "6000-8000",
        "industry": "财务",
        "description": "负责日常账务处理、凭证录入、月度结账与报税申报等财务工作",
        "requirements": "大专以上学历，有会计相关工作经验",
        "payload": {},
    }


def test_staging_row_maps_to_pool_row():
    row = SimpleNamespace(
        title="会计",
        company="A 公司",
        city="广州",
        salary="6000-8000",
        industry="财务",
        description="描述",
        requirements="要求",
        source_url="https://www.zhipin.com/job_detail/x.html",
        raw_payload=None,
    )
    pool = staging_row_to_pool_row(row)
    assert pool["title"] == "会计"
    assert pool["payload"] == {}


def test_pending_rows_count_toward_the_quota():
    report = asyncio.run(
        shortage_report(_EmptySession(), min_postings=5, pending_rows=[_posting() for _ in range(3)])
    )
    assert report["min_postings"] == 5
    assert report["shortage_count"] == 1
    assert report["total_need"] == 2
    group = report["groups"][0]
    assert (group["title"], group["have"], group["need"]) == ("会计", 3, 2)


def test_shortage_uses_merged_grouping_so_it_can_actually_fill(monkeypatch):
    """4 条初级 + 4 条中级：按等级数永远差，按合并后的「不限」只差 1 条。"""
    pending = [
        dict(_posting(), description="应届毕业生，负责账务处理", salary="5000") for _ in range(4)
    ] + [dict(_posting(), description="要求3-5年工作经验，负责总账", salary="9000") for _ in range(4)]
    report = asyncio.run(shortage_report(_EmptySession(), min_postings=5, pending_rows=pending))
    assert [(item["level"], item["have"], item["need"]) for item in report["groups"]] == [
        ("不限", 8, 0)
    ]
    assert report["shortage_count"] == 0
    assert report["total_need"] == 0


def test_quota_met_leaves_no_shortage_and_no_targets():
    report = asyncio.run(
        shortage_report(_EmptySession(), min_postings=5, pending_rows=[_posting() for _ in range(5)])
    )
    assert report["shortage_count"] == 0
    assert report["ready_count"] == 1
    assert report["total_need"] == 0
    assert build_fill_targets(report, task_id=1) == []


def test_fill_targets_ask_for_more_than_the_gap():
    report = asyncio.run(
        shortage_report(_EmptySession(), min_postings=5, pending_rows=[_posting() for _ in range(2)])
    )
    targets = build_fill_targets(
        report,
        task_id=7,
        city="广州",
        industry_code="finance",
        max_per_group=5,
        multiplier=3,
    )
    assert len(targets) == 1
    target = targets[0]
    assert target.title == "会计"
    # 差 3 条 × 系数 3 = 9：闸门和去重会吃掉一部分，按 1:1 要必然补不满
    assert target.max_items == 9
    assert target.city == "广州"
    assert target.task_id == 7
    assert target.industry_code == "finance"


def test_fill_targets_respect_caps_and_skip_blocked_groups():
    report = asyncio.run(
        shortage_report(
            _EmptySession(),
            min_postings=5,
            pending_rows=[_posting("会计"), _posting("出纳"), _posting("会计")],
        )
    )
    assert report["shortage_count"] == 2

    capped = build_fill_targets(report, task_id=1, max_targets=1, max_per_group=5, multiplier=1)
    assert len(capped) == 1

    blocked = {report["groups"][0]["title_key"]}
    rest = build_fill_targets(report, task_id=1, exclude_title_keys=blocked)
    assert rest
    assert all(target.title != report["groups"][0]["title"] for target in rest)


# ── 补采循环：差几条补几条，凑满就停，绝不无限转 ────────────────────────────


class _StepCtx:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *_exc):
        return False


class _Ctx:
    def __init__(self) -> None:
        self.task = SimpleNamespace(id=1, industry_code="", input={})
        self.stats: dict = {}
        self.needs_review = False
        self.session = None

    def step(self, *_args, **_kwargs):
        return _StepCtx()

    def warning(self, _message: str) -> None:
        pass


def _settings(max_rounds: int = 5) -> SimpleNamespace:
    return SimpleNamespace(
        aggregate_min_postings=5,
        collect_quota_fill_enabled=True,
        collect_quota_max_rounds=max_rounds,
        collect_quota_max_targets=8,
        collect_quota_max_per_group=5,
        collect_quota_target_multiplier=3,
    )


def _report(have: int) -> dict:
    need = max(0, 5 - have)
    return {
        "min_postings": 5,
        "groups": [{"title_key": "会计", "title": "会计", "level": "中级", "have": have, "need": need}],
        "shortage_count": 1 if need else 0,
        "ready_count": 0 if need else 1,
        "total_need": need,
    }


def _run_fill(monkeypatch, gains: list[int], max_rounds: int = 5) -> tuple[dict, dict]:
    pool = {"have": 0, "call": 0}
    counters = {"collected": 0, "staged": 0, "rejected": 0, "duplicated": 0, "targets_done": 1}

    async def fake_report(_session, **_kwargs):
        pool["call"] += 1
        return _report(pool["have"])

    async def fake_pending():
        return []

    async def fake_fetch(_adapter, _target, _seen, stats):
        pool["have"] += gains[min(pool["call"] - 1, len(gains) - 1)]
        stats["staged"] += gains[min(pool["call"] - 1, len(gains) - 1)]

    monkeypatch.setattr(job_collect_module, "get_settings", lambda: _settings(max_rounds))
    monkeypatch.setattr(job_collect_module, "shortage_report", fake_report)
    workflow = JobCollectWorkflow(_Ctx())
    monkeypatch.setattr(workflow, "_pending_pool_rows", fake_pending)
    monkeypatch.setattr(workflow, "_fetch_and_stage", fake_fetch)

    async def fake_title_keys(_targets):
        return {"会计"}

    monkeypatch.setattr(workflow, "_task_title_keys", fake_title_keys)

    result = asyncio.run(
        workflow._fill_quota(
            adapter=None,
            seen=set(),
            counters=counters,
            started_at=time.monotonic(),
            budget_s=0,
            payload={},
            original_targets=[SimpleNamespace(title="会计")],
        )
    )
    return result, pool


def test_fill_quota_stops_as_soon_as_the_quota_is_met(monkeypatch):
    result, pool = _run_fill(monkeypatch, gains=[2, 2, 2, 2])
    assert result["stop_reason"] == "filled"
    # 0 → 2 → 4 → 6：第 4 轮发报告就发现够了，不该多抓一轮
    assert pool["have"] == 6
    assert len(result["rounds"]) == 3
    assert result["shortages"] == []


def test_fill_quota_stops_when_a_round_gains_nothing(monkeypatch):
    result, _pool = _run_fill(monkeypatch, gains=[0, 5, 5])
    # 一条新样本都捞不到 = 这个关键词在平台上采空了，继续翻只会把额度耗成风控
    assert result["stop_reason"] == "no_gain"
    assert len(result["rounds"]) == 1


def test_fill_quota_respects_the_round_cap(monkeypatch):
    result, _pool = _run_fill(monkeypatch, gains=[2, 2, 2], max_rounds=2)
    assert result["stop_reason"] == "max_rounds"
    assert len(result["rounds"]) == 2
    # 没凑满也要把"还差几条"带出去，管理端才看得到该补什么
    assert result["shortages"] == [{"title": "会计", "have": 4, "need": 1}]


def test_fill_quota_stops_instead_of_crashing_when_a_target_is_interrupted(monkeypatch):
    """补采途中被风控/登录失效打断：带着已有数据收尾，不让整条采集任务变失败。"""
    pool = {"have": 0, "call": 0}
    counters = {"collected": 0, "staged": 0, "rejected": 0, "duplicated": 0, "targets_done": 1}

    async def fake_report(_session, **_kwargs):
        pool["call"] += 1
        return _report(pool["have"])

    async def fake_pending():
        return []

    async def fake_fetch(_adapter, _target, _seen, stats):
        raise RuntimeError("登录墙：请重新登录")

    monkeypatch.setattr(job_collect_module, "get_settings", lambda: _settings(5))
    monkeypatch.setattr(job_collect_module, "shortage_report", fake_report)
    workflow = JobCollectWorkflow(_Ctx())
    monkeypatch.setattr(workflow, "_pending_pool_rows", fake_pending)
    monkeypatch.setattr(workflow, "_fetch_and_stage", fake_fetch)

    async def fake_title_keys(_targets):
        return {"会计"}

    monkeypatch.setattr(workflow, "_task_title_keys", fake_title_keys)

    result = asyncio.run(
        workflow._fill_quota(
            adapter=None,
            seen=set(),
            counters=counters,
            started_at=time.monotonic(),
            budget_s=0,
            payload={},
            original_targets=[SimpleNamespace(title="会计")],
        )
    )
    assert result["stop_reason"].startswith("补采被中断")
    assert "登录墙" in result["stop_reason"]
    assert len(result["rounds"]) == 1
    assert result["shortages"] == [{"title": "会计", "have": 0, "need": 5}]


def test_fill_quota_skips_when_budget_is_almost_gone(monkeypatch):
    """预算剩不到 15% 就不起新目标：不能让补采把任务拖超时。"""
    counters = {"collected": 0, "staged": 0, "rejected": 0, "duplicated": 0, "targets_done": 1}
    monkeypatch.setattr(job_collect_module, "get_settings", lambda: _settings(5))

    async def fake_report(_session, **_kwargs):  # pragma: no cover - 安全网，不该被调用
        raise AssertionError("预算不够时不该再算缺口")

    monkeypatch.setattr(job_collect_module, "shortage_report", fake_report)
    workflow = JobCollectWorkflow(_Ctx())

    async def fake_title_keys(_targets):
        return {"会计"}

    monkeypatch.setattr(workflow, "_task_title_keys", fake_title_keys)

    result = asyncio.run(
        workflow._fill_quota(
            adapter=None,
            seen=set(),
            counters=counters,
            started_at=time.monotonic() - 950,
            budget_s=1000,
            payload={},
            original_targets=[SimpleNamespace(title="会计")],
        )
    )
    assert result["stop_reason"].startswith("采集时间预算")
    assert result["rounds"] == []


class TestQuotaFollowupTask:
    """审批通过后仍有缺口 → 自动建补采任务（含防死循环护栏）。"""

    def _run(self, monkeypatch, *, shortages, source_input=None, open_tasks=(), max_depth=2):
        from app.config import get_settings
        from app.domain.models.agent_task import AgentTask
        from app.domain.services.quota_followup_service import enqueue_quota_followup

        monkeypatch.setattr(get_settings(), "collect_quota_followup_max_depth", max_depth, raising=False)
        added: list = []

        class FakeSession:
            async def execute(self, *_a, **_k):
                class _Scalars:
                    def all(self):
                        return list(open_tasks)

                class _Result:
                    def scalars(self):
                        return _Scalars()

                return _Result()

            def add(self, obj):
                added.append(obj)

            async def flush(self):
                pass

        session = FakeSession()
        source = AgentTask(
            id=11,
            task_key="job_collect-abc",
            task_type="job_collect",
            adapter="boss_browser",
            industry_code="finance",
            input=source_input or {"titles": ["会计"], "city": "广州"},
            status="awaiting_review",
        )
        result = asyncio.run(enqueue_quota_followup(session, source_task=source, shortages=shortages))
        return result, added

    def test_creates_one_followup_task_with_bounded_items(self, monkeypatch):
        result, added = self._run(
            monkeypatch,
            shortages=[
                {"title": "会计", "have": 3, "need": 2},
                {"title": "出纳", "have": 4, "need": 1},
            ],
        )
        assert result is not None and added and added[0] is result
        payload = result.input
        assert result.task_type == "job_collect"
        assert result.trigger == "quota_followup"
        assert result.adapter == "boss_browser"
        assert payload["titles"] == ["会计", "出纳"]
        assert payload["max_items"] == 6  # 最大缺口 2 × 系数 3
        assert payload["quota_followup_from"] == 11
        assert payload["quota_followup_depth"] == 1
        assert payload["city"] == "广州"

    def test_stops_after_max_depth(self, monkeypatch):
        result, added = self._run(
            monkeypatch,
            shortages=[{"title": "会计", "have": 3, "need": 2}],
            source_input={"titles": ["会计"], "quota_followup_depth": 2},
        )
        assert result is None and not added

    def test_does_not_duplicate_when_a_followup_is_still_open(self, monkeypatch):
        from app.domain.models.agent_task import AgentTask

        open_task = AgentTask(
            id=12,
            task_key="job_collect-def",
            task_type="job_collect",
            input={"quota_followup_from": 11, "quota_followup_depth": 1},
            status="running",
        )
        result, added = self._run(
            monkeypatch,
            shortages=[{"title": "会计", "have": 3, "need": 2}],
            open_tasks=[open_task],
        )
        assert result is None and not added

    def test_no_shortage_or_disabled_creates_nothing(self, monkeypatch):
        result, added = self._run(monkeypatch, shortages=[])
        assert result is None and not added
        result, added = self._run(
            monkeypatch,
            shortages=[{"title": "会计", "have": 3, "need": 2}],
            max_depth=0,
        )
        assert result is None and not added
