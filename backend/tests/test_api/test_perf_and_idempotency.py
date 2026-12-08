"""S12-4 性能基线 + 幂等语义（进程内 TestClient，测试库）。"""

from __future__ import annotations

import statistics
import time

import pytest


def _latency_ms(client, path: str, headers: dict, rounds: int = 5) -> list[float]:
    values = []
    for _ in range(rounds):
        start = time.perf_counter()
        resp = client.get(path, headers=headers)
        values.append((time.perf_counter() - start) * 1000)
        assert resp.status_code == 200, f"{path} -> {resp.status_code}: {resp.text[:120]}"
    return values


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, round(0.95 * (len(ordered) - 1))))
    return ordered[index]


# ── 性能：关键读接口 P95 ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "path,threshold_ms",
    [
        ("/api/v1/auth/me", 300),
        ("/api/v1/journey/status", 500),
        ("/api/v1/profile/snapshots", 500),
        ("/api/v1/reports/records", 500),
        ("/api/v1/jobs?limit=10", 800),
        ("/api/v1/jobs/facets", 800),
        ("/api/v1/chat/sessions", 500),
    ],
)
def test_read_endpoint_p95_within_budget(client, authed_user, path: str, threshold_ms: int):
    headers = {"Authorization": client.headers["Authorization"]}
    values = _latency_ms(client, path, headers)
    p95 = _p95(values)
    print(f"[perf] {path} median={statistics.median(values):.0f}ms p95={p95:.0f}ms")
    assert p95 < threshold_ms, f"{path} p95={p95:.0f}ms 超出预算 {threshold_ms}ms"


def test_jobs_limit_100_is_capped_and_fast(client, authed_user):
    headers = {"Authorization": client.headers["Authorization"]}
    start = time.perf_counter()
    resp = client.get("/api/v1/jobs?limit=100", headers=headers)
    elapsed = (time.perf_counter() - start) * 1000
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) <= 100
    assert elapsed < 2000, f"limit=100 耗时 {elapsed:.0f}ms"


# ── 幂等：PUT 同值重复、DELETE 重复 ────────────────────────────────────────


def test_put_user_same_payload_is_idempotent(client, authed_user):
    headers = {"Authorization": client.headers["Authorization"]}
    resp = client.get("/api/v1/auth/me", headers=headers)
    user_id = resp.json()["id"]
    payload = {"email": f"idem_{user_id}@example.com"}
    first = client.put(f"/api/v1/users/{user_id}", json=payload, headers=headers)
    second = client.put(f"/api/v1/users/{user_id}", json=payload, headers=headers)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json().get("email") == second.json().get("email") == payload["email"]


def test_delete_chat_session_twice_returns_404_second_time(client, authed_user):
    headers = {"Authorization": client.headers["Authorization"]}
    created = client.post("/api/v1/chat/sessions", json={"title": "幂等删除"}, headers=headers)
    assert created.status_code == 201
    session_id = created.json()["id"]
    first = client.delete(f"/api/v1/chat/sessions/{session_id}", headers=headers)
    second = client.delete(f"/api/v1/chat/sessions/{session_id}", headers=headers)
    assert first.status_code in {200, 204}, first.text
    assert second.status_code == 404, f"重复删除应 404，实际 {second.status_code}"


def test_create_two_sessions_are_distinct(client, authed_user):
    """会话创建不是幂等操作（每次都是新会话），但两条记录必须互不影响。"""
    headers = {"Authorization": client.headers["Authorization"]}
    a = client.post("/api/v1/chat/sessions", json={"title": "会话 A"}, headers=headers)
    b = client.post("/api/v1/chat/sessions", json={"title": "会话 B"}, headers=headers)
    assert a.status_code == b.status_code == 201
    assert a.json()["id"] != b.json()["id"]
