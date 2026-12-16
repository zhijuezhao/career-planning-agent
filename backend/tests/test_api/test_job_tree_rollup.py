"""岗位二级树第二步接口验证：大类汇总画像由子画像汇总生成，并把子画像挂到自己下面。"""

from __future__ import annotations

import asyncio
import time

from app.core.dedup_keys import normalise_title
from app.domain.models.collect import IndustryTaxonomy, JobFamily
from app.domain.models.job import JobProfile
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from tests.conftest import test_session_factory

_TS = str(int(time.time() * 1000))
_CODE = f"test_tree_{_TS}"
_CAT_TITLE = f"前端开发大类{_TS}"
_WEB_TITLE = f"Web前端{_TS}"
_MINI_TITLE = f"小程序前端{_TS}"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _cleanup(category_profile_id: int | None = None) -> None:
    async def _run():
        async with test_session_factory() as session:
            if category_profile_id is not None:
                await session.execute(delete(JobProfile).where(JobProfile.id == category_profile_id))
            await session.execute(
                delete(JobProfile).where(JobProfile.title.in_([_WEB_TITLE, _MINI_TITLE]))
            )
            await session.execute(delete(JobFamily).where(JobFamily.industry_code == _CODE))
            await session.execute(delete(IndustryTaxonomy).where(IndustryTaxonomy.code == _CODE))
            await session.commit()

    asyncio.run(_run())


def _seed_children(child_ids: list[int]) -> None:
    async def _run():
        async with test_session_factory() as session:
            session.add_all(
                [
                    JobProfile(
                        title=_WEB_TITLE,
                        level="初级",
                        employment_type="全职",
                        node_type="specialty",
                        family_id=child_ids[0],
                        industry="互联网",
                        hard_skills={"tags": ["HTML", "Vue"], "bonus_tags": ["TypeScript"]},
                        salary_range="8000-12000",
                        education_requirement="大专",
                        aggregate_card={"core_skills": ["Vue", "JavaScript"], "posting_count": 5},
                    ),
                    JobProfile(
                        title=_MINI_TITLE,
                        level="不限",
                        employment_type="全职",
                        node_type="specialty",
                        family_id=child_ids[1],
                        industry="互联网",
                        hard_skills={"tags": ["JavaScript", "小程序"]},
                        salary_range="9000-14000",
                        education_requirement="本科",
                        aggregate_card={"posting_count": 6},
                    ),
                ]
            )
            await session.commit()

    asyncio.run(_run())


def test_rollup_creates_category_profile_and_links_children(
    client: TestClient, admin_token: str
):
    category_profile_id = None
    try:
        created = client.post(
            "/api/v1/admin/collect/industries",
            json={"code": _CODE, "name": f"测试树行业{_TS}", "aliases": []},
            headers=_auth(admin_token),
        )
        assert created.status_code == 201, created.text

        cat = client.post(
            "/api/v1/admin/collect/families",
            json={"industry_code": _CODE, "title": _CAT_TITLE, "level": 1, "status": "approved"},
            headers=_auth(admin_token),
        )
        assert cat.status_code == 201, cat.text
        cat_id = cat.json()["id"]

        child_ids: list[int] = []
        for title in (_WEB_TITLE, _MINI_TITLE):
            resp = client.post(
                "/api/v1/admin/collect/families",
                json={
                    "industry_code": _CODE,
                    "title": title,
                    "level": 2,
                    "parent_id": cat_id,
                    "status": "approved",
                },
                headers=_auth(admin_token),
            )
            assert resp.status_code == 201, resp.text
            child_ids.append(resp.json()["id"])
        _seed_children(child_ids)

        rolled = client.post(
            "/api/v1/admin/collect/families/rollup",
            json={"industry_code": _CODE},
            headers=_auth(admin_token),
        )
        assert rolled.status_code == 200, rolled.text
        stats = rolled.json()
        assert stats["categories"] == 1
        assert stats["rolled"] == 1
        assert stats["linked_profiles"] == 2

        async def _check():
            async with test_session_factory() as session:
                cat_profile = (
                    await session.execute(
                        select(JobProfile).where(
                            JobProfile.title_key == normalise_title(_CAT_TITLE),
                            JobProfile.node_type == "category",
                        )
                    )
                ).scalar_one_or_none()
                assert cat_profile is not None
                assert cat_profile.family_id == cat_id
                assert cat_profile.parent_id is None
                assert cat_profile.salary_range == "8500-13000"  # 中位区间
                assert cat_profile.hard_skills["tags"][0] == "JavaScript"
                children = list(
                    (
                        await session.execute(
                            select(JobProfile).where(JobProfile.title.in_([_WEB_TITLE, _MINI_TITLE]))
                        )
                    ).scalars()
                )
                assert {c.parent_id for c in children} == {cat_profile.id}
                return cat_profile.id

        category_profile_id = asyncio.run(_check())
    finally:
        _cleanup(category_profile_id)
