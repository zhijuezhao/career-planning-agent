import asyncio
import importlib
import os
import sys
import time
import types

import pytest
import starlette.testclient as _tc
from fastapi import APIRouter

# ── Build a flat `app.api.v1` package exposing ONLY the auth + profile routers ──
# The real `app.api.v1/__init__.py` imports the R-2.1-would-block admin router
# (`admin/career.py → GrowthPath`, deleted in Task 1), so `import app.main`
# must see a stub module that provides `router` without the wall.
_API_V1_PKG = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "app", "api", "v1"))


def _build_v1_router():
    pkg = types.ModuleType("app.api.v1")
    pkg.__path__ = [_API_V1_PKG]
    sys.modules.setdefault("app.api.v1", pkg)
    outer = APIRouter()
    profile = importlib.import_module("app.api.v1.profile").router
    auth = importlib.import_module("app.api.v1.auth").router
    outer.include_router(profile, prefix="", tags=["profile"])
    outer.include_router(auth, prefix="/auth", tags=["auth"])
    pkg.router = outer
    return outer


_BUILD_LOCKED = False


def _locked_v1_router():
    """Build once (module scope), reuse across fixtures."""
    global _BUILD, _BUILD_LOCKED
    if not _BUILD_LOCKED:
        _BUILD = _build_v1_router()
        _BUILD_LOCKED = True
    return _BUILD


_BUILD = None


@pytest.fixture(scope="module")
def app():
    from app.infrastructure.database import async_session_factory

    # `_locked_v1_router()` 靠副作用替换 /api/v1 的 stub router，返回值不需要
    _locked_v1_router()
    main = importlib.import_module("app.main")
    fastapi_app = main.create_app()
    # The stub router is already included by create_app under /api/v1; the
    # dependency override pipes get_db through the TestClient's event loop.
    async def _override_get_db():
        async with async_session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    from app.infrastructure.database import get_db

    fastapi_app.dependency_overrides[get_db] = _override_get_db
    return fastapi_app


@pytest.fixture(scope="module")
def client(app):
    with _tc.TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def authed_user(client):
    uname = f"snap_{int(time.time() * 1000)}"
    r = client.post("/api/v1/auth/register", json={"username": uname, "password": "testpass123456"})
    assert r.status_code == 201, r.text
    user_id = r.json()["id"]
    r = client.post("/api/v1/auth/login", json={"username": uname, "password": "testpass123456"})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    return {"headers": {"Authorization": f"Bearer {token}"}, "user_id": user_id}


def _poll_until_done(client, headers, task_id, tries=20, interval=0.2):
    """轮询到 done/failed（两个都是终态）。返回最后一次响应。"""
    r = None
    for _ in range(tries):
        time.sleep(interval)
        r = client.get(f"/api/v1/profile/snapshot/{task_id}", headers=headers)
        if r.status_code == 200 and r.json().get("status") in ("done", "failed"):
            return r
    return r


# ── tests ────────────────────────────────────────────────────────────────────

#: 六维齐全的表单（Step 13 快照闸门：缺维会被 422 拒绝）
_SIX_DIM = {
    dim: 6.0
    for dim in (
        "专业技术能力",
        "实践经验背景",
        "通用软素质",
        "职业匹配度",
        "成长潜力",
        "基础资质条件",
    )
}


def test_profile_put_get_roundtrip(client, authed_user):
    headers = authed_user["headers"]
    form = {"basic": {"name": "Zhang San"}, "intention": {"positions": ["backend"]}}
    r = client.put("/api/v1/profile", json={"resume_form": form}, headers=headers)
    assert r.status_code == 200
    assert r.json()["resume_form"] == form
    r = client.get("/api/v1/profile", headers=headers)
    assert r.status_code == 200
    assert r.json()["resume_form"] == form


def test_snapshot_create_poll_list_detail(client, authed_user):
    headers = authed_user["headers"]
    # Step 13：快照闸门要求六维齐全（要么有分、要么显式声明"暂时没有"），
    # 所以这里给一份完整的六维分（6.0 = 达标线），否则会被 422 拦下。
    form = {"basic": {"name": "Zhang San"}, "six_dim_scores": _SIX_DIM}
    client.put("/api/v1/profile", json={"resume_form": form}, headers=headers)

    r = client.post("/api/v1/profile/snapshot", headers=headers)
    assert r.status_code == 200
    task_id = r.json()["task_id"]

    poll = _poll_until_done(client, headers, task_id)
    assert poll.status_code == 200
    assert poll.json()["status"] == "done"
    sid1 = poll.json()["snapshot_id"]

    lst = client.get("/api/v1/profile/snapshots", headers=headers)
    assert lst.status_code == 200
    items = lst.json()
    assert isinstance(items, list)
    assert any(item["id"] == sid1 for item in items)
    assert "serial_no" in items[0]
    assert "form" not in items[0]

    det = client.get(f"/api/v1/profile/snapshots/{sid1}", headers=headers)
    assert det.status_code == 200
    data = det.json()
    assert data["id"] == sid1
    assert data["form"] == form
    assert isinstance(data["has_embedding"], bool)


def test_snapshot_dedup_same_id(client, authed_user):
    headers = authed_user["headers"]
    r1 = client.post("/api/v1/profile/snapshot", headers=headers)
    assert r1.status_code == 200
    task_id1 = r1.json()["task_id"]
    poll1 = _poll_until_done(client, headers, task_id1)
    sid1 = poll1.json()["snapshot_id"]

    r2 = client.post("/api/v1/profile/snapshot", headers=headers)
    assert r2.status_code == 200
    task_id2 = r2.json()["task_id"]
    assert task_id2 != task_id1
    poll2 = _poll_until_done(client, headers, task_id2)
    assert poll2.json()["snapshot_id"] == sid1

    lst = client.get("/api/v1/profile/snapshots", headers=headers)
    assert len(lst.json()) == 1


def test_unknown_task_404(client, authed_user):
    r = client.get("/api/v1/profile/snapshot/deadbeef", headers=authed_user["headers"])
    assert r.status_code == 404


# ── C 方案 S11：证据池随快照冻结 ──────────────────────────────────────────────


def test_snapshot_freezes_evidence_pool_stably(client, authed_user):
    """证据池随快照冻结，且按 id 自然序稳定化（保证去重比较不被顺序抖动破坏）。"""
    headers = authed_user["headers"]
    form = {
        "basic": {"name": "证据测试"},
        "six_dim_scores": _SIX_DIM,
        "evidence_pool": [
            {"id": "p10", "type": "work", "text": "第十条"},
            {"id": "p2", "type": "work", "text": "第二条"},
            {"id": "supp:成长潜力:1", "type": "course", "text": "补充"},
        ],
    }
    client.put("/api/v1/profile", json={"resume_form": form}, headers=headers)

    task_id = client.post("/api/v1/profile/snapshot", headers=headers).json()["task_id"]
    poll = _poll_until_done(client, headers, task_id)
    assert poll.json()["status"] == "done"
    sid = poll.json()["snapshot_id"]

    detail = client.get(f"/api/v1/profile/snapshots/{sid}", headers=headers).json()
    assert [item["id"] for item in detail["evidence_pool"]] == [
        "p2",
        "p10",
        "supp:成长潜力:1",
    ]
    # form 里冻结的证据顺序也一致（快照去重要用）
    assert [item["id"] for item in detail["form"]["evidence_pool"]] == [
        "p2",
        "p10",
        "supp:成长潜力:1",
    ]

    # 同一份表单再点一次：稳定序保证命中去重，不会重复建快照
    again = client.post("/api/v1/profile/snapshot", headers=headers).json()["task_id"]
    poll2 = _poll_until_done(client, headers, again)
    assert poll2.json()["snapshot_id"] == sid


def test_snapshot_without_evidence_returns_empty_list(client, authed_user):
    headers = authed_user["headers"]
    client.put(
        "/api/v1/profile",
        json={"resume_form": {"basic": {"name": "无证据"}, "six_dim_scores": _SIX_DIM}},
        headers=headers,
    )
    task_id = client.post("/api/v1/profile/snapshot", headers=headers).json()["task_id"]
    poll = _poll_until_done(client, headers, task_id)
    sid = poll.json()["snapshot_id"]

    detail = client.get(f"/api/v1/profile/snapshots/{sid}", headers=headers).json()
    assert detail["evidence_pool"] == []


# ── 审计 A：任务状态落库（多 worker / 重启可读）───────────────────────────────


def test_task_row_is_persisted_in_db(client, authed_user):
    """POST 必须先在 `snapshot_tasks` 里落一行 —— 别的 worker 才能回答轮询。"""
    headers = authed_user["headers"]
    client.put(
        "/api/v1/profile",
        json={"resume_form": {"six_dim_scores": _SIX_DIM}},
        headers=headers,
    )

    r = client.post("/api/v1/profile/snapshot", headers=headers)
    assert r.status_code == 200
    task_id = r.json()["task_id"]

    poll = _poll_until_done(client, headers, task_id)
    assert poll.json()["status"] == "done"

    async def _read_task():
        from app.domain.models.snapshot_task import SnapshotTask
        from app.infrastructure.database import async_session_factory
        from sqlalchemy import select

        async with async_session_factory() as session:
            return (
                await session.execute(
                    select(SnapshotTask).where(SnapshotTask.task_id == task_id)
                )
            ).scalar_one_or_none()

    task = asyncio.run(_read_task())
    assert task is not None, "任务状态必须落库，不能只在进程内存里"
    assert task.status == "done"
    assert task.snapshot_id == poll.json()["snapshot_id"]


def test_poll_other_users_task_is_404(client, authed_user):
    """轮询限定本人：别人的 task_id 一律 404（不泄露"画像生成完了没"）。"""
    headers = authed_user["headers"]
    client.put(
        "/api/v1/profile",
        json={"resume_form": {"six_dim_scores": _SIX_DIM}},
        headers=headers,
    )
    task_id = client.post("/api/v1/profile/snapshot", headers=headers).json()["task_id"]

    uname = f"snap_intruder_{int(time.time() * 1000)}"
    client.post("/api/v1/auth/register", json={"username": uname, "password": "testpass123456"})
    token = client.post(
        "/api/v1/auth/login", json={"username": uname, "password": "testpass123456"}
    ).json()["access_token"]

    r = client.get(
        f"/api/v1/profile/snapshot/{task_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 404


def test_stale_running_task_becomes_failed(client, authed_user):
    """服务重启后遗留的 running 行：轮询按超时判 failed，前端不会无限转圈。"""
    headers = authed_user["headers"]
    task_id = "stale" + str(int(time.time() * 1000))

    async def _insert_stale() -> int:
        from datetime import datetime, timedelta, timezone

        from app.domain.models.snapshot_task import SnapshotTask
        from app.domain.services.snapshot_task_service import SNAPSHOT_TASK_TIMEOUT_SECONDS
        from app.infrastructure.database import async_session_factory

        async with async_session_factory() as session:
            session.add(
                SnapshotTask(
                    task_id=task_id,
                    user_id=authed_user["user_id"],
                    status="running",
                    created_at=datetime.now(timezone.utc)
                    - timedelta(seconds=SNAPSHOT_TASK_TIMEOUT_SECONDS + 60),
                )
            )
            await session.commit()
        return 0

    asyncio.run(_insert_stale())

    r = client.get(f"/api/v1/profile/snapshot/{task_id}", headers=headers)
    assert r.status_code == 200
    assert r.json()["status"] == "failed"
    assert "超时" in r.json()["message"]


def test_failed_task_records_message(client, authed_user):
    """后台失败也要落库成 failed + 原因（否则轮询永远 running）。"""
    headers = authed_user["headers"]
    client.put(
        "/api/v1/profile",
        json={"resume_form": {"six_dim_scores": _SIX_DIM}},
        headers=headers,
    )

    from unittest.mock import patch

    with patch(
        "app.api.v1.profile.create_profile_snapshot",
        side_effect=RuntimeError("embedding 服务炸了"),
    ):
        r = client.post("/api/v1/profile/snapshot", headers=headers)
        assert r.status_code == 200
        task_id = r.json()["task_id"]
        poll = _poll_until_done(client, headers, task_id, tries=30, interval=0.2)

    assert poll.json()["status"] == "failed"
    assert "embedding 服务炸了" in poll.json()["message"]
