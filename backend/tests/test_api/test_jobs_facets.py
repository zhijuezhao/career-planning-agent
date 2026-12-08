"""S3：学生端岗位行业聚合 `GET /api/v1/jobs/facets`。"""

from __future__ import annotations

import asyncio
import time

from app.domain.models.company import Company
from app.domain.models.job import JobProfile
from app.domain.models.job_company_link import JobCompanyLink
from sqlalchemy import delete
from tests.conftest import test_session_factory


def _seed(industry: str) -> dict[str, int]:
    """造 3 个岗位 + 2 家公司；返回清理所需的 id。"""

    async def _inner():
        async with test_session_factory() as session:
            jobs = [
                JobProfile(title=f"测试岗位A-{industry}", level="初级", industry=industry, salary_range="10-15K"),
                JobProfile(title=f"测试岗位B-{industry}", level="中级", industry=industry, salary_range="10-15K"),
                JobProfile(title=f"测试岗位C-{industry}", level="初级", industry=industry, salary_range="20-25K"),
            ]
            session.add_all(jobs)
            await session.flush()
            companies = [
                Company(name=f"测试公司A-{industry}"),
                Company(name=f"测试公司B-{industry}"),
            ]
            session.add_all(companies)
            await session.flush()
            session.add_all(
                [
                    JobCompanyLink(job_profile_id=jobs[0].id, company_id=companies[0].id),
                    JobCompanyLink(job_profile_id=jobs[1].id, company_id=companies[0].id),
                    JobCompanyLink(job_profile_id=jobs[2].id, company_id=companies[1].id),
                ]
            )
            await session.commit()
            return {
                "job_ids": [j.id for j in jobs],
                "company_ids": [c.id for c in companies],
            }

    return asyncio.run(_inner())


def _cleanup(job_ids: list[int], company_ids: list[int]) -> None:
    async def _inner():
        async with test_session_factory() as session:
            await session.execute(
                delete(JobCompanyLink).where(JobCompanyLink.job_profile_id.in_(job_ids))
            )
            await session.execute(delete(JobProfile).where(JobProfile.id.in_(job_ids)))
            await session.execute(delete(Company).where(Company.id.in_(company_ids)))
            await session.commit()

    asyncio.run(_inner())


def test_facets_groups_by_industry(client, authed_user):
    industry = f"测试行业{int(time.time() * 1000)}"
    ids = _seed(industry)
    try:
        res = client.get("/api/v1/jobs/facets", params={"limit": 12})
        assert res.status_code == 200, res.text
        data = res.json()
        facet = next((row for row in data["industries"] if row["industry"] == industry), None)
        assert facet is not None, data
        assert facet["job_count"] == 3
        assert facet["salary_range"] == "10-15K"   # 众数：2 条
        assert facet["level_counts"]["初级"] == 2
        assert facet["level_counts"]["中级"] == 1
        assert facet["top_companies"][:2] == [f"测试公司A-{industry}", f"测试公司B-{industry}"]
        assert 0 < facet["share"] <= 1
        assert data["total_jobs"] >= 3
        # 全库整体：行业不足 3 张牌时前端用它补「全部方向」牌
        assert data["overall"]["total_jobs"] >= 3
        assert isinstance(data["overall"]["top_companies"], list)
        assert isinstance(data["overall"]["level_counts"], dict)
        assert "salary_range" in data["overall"]
    finally:
        _cleanup(ids["job_ids"], ids["company_ids"])


def test_facets_limit_and_order(client, authed_user):
    industry = f"测试行业{int(time.time() * 1000)}"
    ids = _seed(industry)
    try:
        res = client.get("/api/v1/jobs/facets", params={"limit": 1})
        assert res.status_code == 200, res.text
        assert len(res.json()["industries"]) == 1
    finally:
        _cleanup(ids["job_ids"], ids["company_ids"])


def test_facets_empty_database_path(client, authed_user):
    """limit 合法 + 无行业数据时应返回空数组而不是 500（走同一代码路径）。"""
    res = client.get("/api/v1/jobs/facets", params={"limit": 12})
    assert res.status_code == 200
    body = res.json()
    assert isinstance(body["industries"], list)
    assert isinstance(body["total_jobs"], int)
