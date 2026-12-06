"""F1：行业/岗位族 API 与软删除约束。"""

from __future__ import annotations

import asyncio
import time

from app.domain.models.collect import IndustryTaxonomy, JobFamily
from fastapi.testclient import TestClient
from sqlalchemy import delete
from tests.conftest import test_session_factory

_TS = str(int(time.time() * 1000))
_CODE = f"test_ind_{_TS}"


def _cleanup() -> None:
    async def _run():
        async with test_session_factory() as session:
            await session.execute(delete(JobFamily).where(JobFamily.industry_code == _CODE))
            await session.execute(
                delete(IndustryTaxonomy).where(IndustryTaxonomy.code == _CODE)
            )
            await session.commit()

    asyncio.run(_run())


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_industry_family_soft_delete_constraints(client: TestClient, admin_token: str):
    try:
        created = client.post(
            "/api/v1/admin/collect/industries",
            json={"code": _CODE, "name": f"测试行业{_TS}", "aliases": ["测试"]},
            headers=_auth(admin_token),
        )
        assert created.status_code == 201, created.text

        family = client.post(
            "/api/v1/admin/collect/families",
            json={"industry_code": _CODE, "title": f"测试岗位{_TS}"},
            headers=_auth(admin_token),
        )
        assert family.status_code == 201, family.text
        family_id = family.json()["id"]

        approved = client.post(
            "/api/v1/admin/collect/families/bulk-approve",
            json={"family_ids": [family_id]},
            headers=_auth(admin_token),
        )
        assert approved.status_code == 200
        assert approved.json()["items"][0]["status"] == "approved"

        # 有 approved 岗位族时行业不能停用
        blocked = client.delete(
            f"/api/v1/admin/collect/industries/{_CODE}", headers=_auth(admin_token)
        )
        assert blocked.status_code == 409

        # 先把岗位族退回 draft，再停用行业
        reset = client.patch(
            f"/api/v1/admin/collect/families/{family_id}",
            json={"status": "draft"},
            headers=_auth(admin_token),
        )
        assert reset.status_code == 200

        deleted = client.delete(
            f"/api/v1/admin/collect/industries/{_CODE}", headers=_auth(admin_token)
        )
        assert deleted.status_code == 204
    finally:
        _cleanup()


def test_generate_families_without_llm_is_visible(
    client: TestClient, admin_token: str, monkeypatch
):
    monkeypatch.setattr(
        "app.core.llm.gateway.get_llm_gateway",
        lambda: (_ for _ in ()).throw(RuntimeError("no model")),
    )
    try:
        client.post(
            "/api/v1/admin/collect/industries",
            json={"code": _CODE, "name": f"测试行业{_TS}"},
            headers=_auth(admin_token),
        )
        generated = client.post(
            "/api/v1/admin/collect/families/generate",
            json={"industry_code": _CODE, "limit": 5},
            headers=_auth(admin_token),
        )
        # 没有绑定模型时应返回空列表，而不是伪造草案
        assert generated.status_code == 200
        assert generated.json()["total"] == 0
    finally:
        _cleanup()


def test_collect_requires_admin(client: TestClient):
    assert client.get("/api/v1/admin/collect/industries").status_code == 401
