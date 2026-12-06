from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1._params import IDPath
from app.api.v1.auth import require_auth
from app.domain.models.company import Company
from app.domain.models.job import JobProfile
from app.domain.models.job_company_link import JobCompanyLink
from app.domain.models.user import User
from app.infrastructure.database import get_db
from app.schemas.admin import JobProfileListResponse, JobProfileResponse
from app.schemas.job_facets import JobFacetsResponse, JobIndustryFacet, JobOverallFacet

router = APIRouter()


@router.get("/facets", response_model=JobFacetsResponse)
async def job_facets(
    limit: int = Query(6, ge=1, le=12),
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    """岗位库的行业方向聚合（欢迎页扇形牌数据源）。

    - 只统计 `industry` 非空的岗位；`share = 行业岗位数 / **已分类岗位数**`
      （P0-2：此前分母用全库 83，行业和为 55%，欢迎页占比失真）
    - 薪资取该行业**出现次数最多**的 `salary_range`（众数），不是平均值
    - 代表公司按 (岗位, 公司) 关联表计数取前 3
    - 刻意不返回匹配度：没有用户画像时这个值不存在
    """
    total_jobs = (await db.execute(select(func.count()).select_from(JobProfile))).scalar() or 0
    classified_jobs = (
        await db.execute(
            select(func.count())
            .select_from(JobProfile)
            .where(JobProfile.industry.is_not(None), JobProfile.industry != "")
        )
    ).scalar() or 0

    industry_rows = (
        await db.execute(
            select(JobProfile.industry, func.count().label("cnt"))
            .where(JobProfile.industry.is_not(None), JobProfile.industry != "")
            .group_by(JobProfile.industry)
            .order_by(func.count().desc(), JobProfile.industry.asc())
            .limit(limit)
        )
    ).all()
    names = [row[0] for row in industry_rows]

    level_counts: dict[str, dict[str, int]] = {}
    salary_mode: dict[str, str] = {}
    top_companies: dict[str, list[str]] = {}

    if names:
        # 等级分布：一次分组查询
        level_rows = (
            await db.execute(
                select(JobProfile.industry, JobProfile.level, func.count().label("n"))
                .where(JobProfile.industry.in_(names))
                .group_by(JobProfile.industry, JobProfile.level)
            )
        ).all()
        for industry, level, count in level_rows:
            level_counts.setdefault(industry, {})[level] = int(count)

        # 薪资众数：按 (行业, 薪资) 分组倒序，每个行业取第一条
        salary_rows = (
            await db.execute(
                select(JobProfile.industry, JobProfile.salary_range, func.count().label("n"))
                .where(
                    JobProfile.industry.in_(names),
                    JobProfile.salary_range.is_not(None),
                    JobProfile.salary_range != "",
                )
                .group_by(JobProfile.industry, JobProfile.salary_range)
                .order_by(func.count().desc())
            )
        ).all()
        for industry, salary_range, _count in salary_rows:
            salary_mode.setdefault(industry, salary_range)

        # 代表公司：岗位↔公司关联表计数，每行业取前 3
        company_rows = (
            await db.execute(
                select(JobProfile.industry, Company.name, func.count().label("n"))
                .select_from(JobCompanyLink)
                .join(JobProfile, JobProfile.id == JobCompanyLink.job_profile_id)
                .join(Company, Company.id == JobCompanyLink.company_id)
                .where(JobProfile.industry.in_(names))
                .group_by(JobProfile.industry, Company.id, Company.name)
                .order_by(func.count().desc(), Company.name.asc())
            )
        ).all()
        for industry, company_name, _count in company_rows:
            bucket = top_companies.setdefault(industry, [])
            if len(bucket) < 3 and company_name not in bucket:
                bucket.append(company_name)

    # 全库整体：行业不足 3 张牌时，前端用它补一张真实的「全部方向」牌
    overall_salary = (
        await db.execute(
            select(JobProfile.salary_range, func.count().label("n"))
            .where(JobProfile.salary_range.is_not(None), JobProfile.salary_range != "")
            .group_by(JobProfile.salary_range)
            .order_by(func.count().desc())
            .limit(1)
        )
    ).first()
    overall_level_rows = (
        await db.execute(
            select(JobProfile.level, func.count().label("n")).group_by(JobProfile.level)
        )
    ).all()
    overall_company_rows = (
        await db.execute(
            select(Company.name, func.count().label("n"))
            .select_from(JobCompanyLink)
            .join(Company, Company.id == JobCompanyLink.company_id)
            .group_by(Company.id, Company.name)
            .order_by(func.count().desc(), Company.name.asc())
            .limit(3)
        )
    ).all()
    overall = JobOverallFacet(
        total_jobs=int(total_jobs),
        salary_range=overall_salary[0] if overall_salary else None,
        level_counts={level: int(count) for level, count in overall_level_rows},
        top_companies=[name for name, _count in overall_company_rows],
    )

    industries = [
        JobIndustryFacet(
            industry=industry,
            job_count=int(count),
            share=round(int(count) / classified_jobs, 4) if classified_jobs else 0.0,
            salary_range=salary_mode.get(industry),
            level_counts=level_counts.get(industry, {}),
            top_companies=top_companies.get(industry, []),
        )
        for industry, count in industry_rows
    ]
    return JobFacetsResponse(
        total_jobs=total_jobs,
        unclassified_jobs=max(0, int(total_jobs) - int(classified_jobs)),
        industries=industries,
        overall=overall,
    )


@router.get("", response_model=JobProfileListResponse)
async def list_jobs(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    industry: str | None = None,
    level: str | None = None,
    keyword: str | None = Query(None, max_length=50),
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    """Public job profile list for students."""
    query = select(JobProfile)
    count_query = select(func.count()).select_from(JobProfile)

    if industry:
        query = query.where(JobProfile.industry == industry)
        count_query = count_query.where(JobProfile.industry == industry)
    if level:
        query = query.where(JobProfile.level == level)
        count_query = count_query.where(JobProfile.level == level)
    if keyword:
        pattern = f"%{keyword}%"
        query = query.where(JobProfile.title.ilike(pattern))
        count_query = count_query.where(JobProfile.title.ilike(pattern))

    total = (await db.execute(count_query)).scalar() or 0

    query = query.order_by(JobProfile.id.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    jobs = result.scalars().all()

    return JobProfileListResponse(
        total=total,
        items=[JobProfileResponse.model_validate(j) for j in jobs],
    )


@router.get("/{job_id}", response_model=JobProfileResponse)
async def get_job(
    job_id: IDPath,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    """Public single job profile for students."""
    job = await db.get(JobProfile, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job profile not found")
    return job
