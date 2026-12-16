"""采集节奏与风控冷却（借鉴 BossHunter）。"""

from __future__ import annotations

import json

from app.core.job_agent.collect.browser.pacing import HumanPacer, RiskLock


def _pacer(sleeps: list[float], *, gauss=None, rand=None) -> HumanPacer:
    return HumanPacer(
        delay_min=2.0,
        delay_max=5.0,
        sleep=sleeps.append,
        gauss=gauss or (lambda mean, std: mean),
        rand=rand or (lambda: 0.99),  # 默认不触发"长停顿"，让断言稳定
    )


# ── HumanPacer ───────────────────────────────────────────────────────────────


def test_pacer_waits_around_the_middle_by_default() -> None:
    sleeps: list[float] = []
    pacer = _pacer(sleeps)
    pacer.wait()
    assert sleeps == [3.5], "正态均值落在区间中段"


def test_pacer_clamps_the_long_tail() -> None:
    sleeps: list[float] = []
    pacer = _pacer(sleeps, gauss=lambda mean, std: 500.0)
    pacer.wait()
    assert sleeps == [5.0], "再长的抽样也压到区间上界，不会让任务看起来卡死"


def test_pacer_clamps_the_short_tail_too() -> None:
    """下界也要兑现：真机出现过 band 8~20 秒的等待只等了 7.78 秒，调用方按 band 分类就错位。"""
    sleeps: list[float] = []
    pacer = HumanPacer(
        delay_min=8.0,
        delay_max=20.0,
        sleep=sleeps.append,
        gauss=lambda mean, std: 7.78,
        rand=lambda: 0.99,
    )
    pacer.wait()
    assert sleeps == [8.0]


def test_pacer_adds_a_long_pause_now_and_then() -> None:
    sleeps: list[float] = []
    pacer = HumanPacer(
        delay_min=2.0,
        delay_max=5.0,
        sleep=sleeps.append,
        gauss=lambda mean, std: mean,
        rand=lambda: 0.0,  # 命中 5% 的"犹豫"
        uniform=lambda lo, hi: hi,
    )
    pacer.wait()
    # 3.5 base + 5.0 额外停顿，被上界 5.0 压住
    assert sleeps == [5.0]


def test_pacer_penalises_bursts_of_requests() -> None:
    sleeps: list[float] = []
    pacer = _pacer(sleeps)
    pacer.uniform = lambda lo, hi: lo
    for _ in range(3):  # 15 秒内 3 次 → 已经开始加罚
        pacer.mark()
    pacer.wait()
    assert sleeps[0] > 3.5, "短时间内连着来要额外等一会儿"

    for _ in range(3):
        pacer.mark()
    sleeps.clear()
    pacer.wait()
    assert sleeps[0] == 5.0, "45 秒内 6 次是重罚档，直接靠到上界"


def test_pacer_forgets_old_marks() -> None:
    sleeps: list[float] = []
    pacer = _pacer(sleeps)
    for _ in range(20):
        pacer.mark()
    assert len(pacer._recent) <= 12, "只留最近 12 次，别无限长"
    assert pacer._burst_penalty() > 0


# ── RiskLock ─────────────────────────────────────────────────────────────────


def test_risk_lock_is_inactive_before_anything_happens(tmp_path) -> None:
    lock = RiskLock(tmp_path / "risk.json")
    assert not lock.active()
    assert lock.describe() == ""


def test_risk_lock_blocks_until_it_expires(tmp_path) -> None:
    clock = [1000.0]
    lock = RiskLock(tmp_path / "risk.json", now=lambda: clock[0])
    lock.set("BOSS captcha", 10)

    assert lock.active()
    assert 590 <= lock.remaining() <= 600
    assert "captcha" in lock.describe() and "10 分钟" in lock.describe()

    clock[0] += 601
    assert not lock.active(), "到点自己解锁，不需要人手清文件"


def test_risk_lock_survives_a_restart(tmp_path) -> None:
    path = tmp_path / "risk.json"
    RiskLock(path).set("BOSS rate_limit", 5)
    again = RiskLock(path)  # 新进程重新读同一个文件
    assert again.active()
    assert again.reason() == "BOSS rate_limit"


def test_risk_lock_clear_and_broken_file(tmp_path) -> None:
    path = tmp_path / "risk.json"
    lock = RiskLock(path)
    lock.set("BOSS blocked", 1)
    lock.clear()
    assert not lock.active()

    path.write_text("{不是 JSON", encoding="utf-8")
    assert not lock.active(), "坏文件当成没锁，不能让采集被一个坏文件永久挡住"


def test_risk_lock_payload_is_readable(tmp_path) -> None:
    path = tmp_path / "risk.json"
    RiskLock(path).set("BOSS captcha", 3)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["reason"] == "BOSS captcha"
    assert data["minutes"] == 3
    assert data["until_at"], "给人看的时间也要写进去"


# ── 适配器怎么用这两件东西 ───────────────────────────────────────────────────


def _adapter(tmp_path, kind: str) -> tuple[object, RiskLock]:
    from app.core.job_agent.collect.adapters.boss_browser import BossBrowserAdapter

    lock = RiskLock(tmp_path / "risk.json")
    adapter = BossBrowserAdapter(risk_lock=lock, sleep=lambda _s: None, randint=lambda lo, hi: hi)
    return adapter, lock


def test_adapter_locks_after_a_real_risk_signal(tmp_path) -> None:
    adapter, lock = _adapter(tmp_path, "captcha")
    message = adapter._lock_risk("captcha")

    assert lock.active(), "真风控要上锁，让后面的任务别马上再撞"
    assert "冷却" in message
    assert "captcha" in lock.reason()


def test_adapter_does_not_lock_for_an_expired_login(tmp_path) -> None:
    adapter, lock = _adapter(tmp_path, "login_required")
    assert adapter._lock_risk("login_required") == ""
    assert not lock.active(), "登录态过期不是平台在生气，重登就行，别把采集锁死"


def test_adapter_skips_collecting_while_locked(tmp_path) -> None:
    """冷却期内连搜索页都不打开——直接告诉用户还有多久。"""
    import asyncio

    import pytest
    from app.core.job_agent.collect.adapters.boss_browser import BossBrowserAdapter
    from app.core.job_agent.collect.types import CollectTarget, SourceUnavailable

    class _Chrome:
        opens = 0

        def open(self) -> bool:
            _Chrome.opens += 1
            return True

        def close(self) -> None:
            pass

    lock = RiskLock(tmp_path / "risk.json")
    lock.set("BOSS captcha", 10)
    adapter = BossBrowserAdapter(chrome=_Chrome(), risk_lock=lock, sleep=lambda _s: None)
    target = CollectTarget(task_id=1, industry_code="internet_it", title="前端", max_items=1, max_pages=1)

    with pytest.raises(SourceUnavailable, match="冷却中"):
        asyncio.run(adapter.fetch(target))
