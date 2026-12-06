"""学生端岗位「行业方向」聚合（S3 欢迎页扇形牌用）。

只做**真实数据聚合**：行业计数、薪资众数、等级分布、代表公司。
刻意不返回「匹配度」——没有用户画像时不存在这个值，不能编。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class JobIndustryFacet(BaseModel):
    """一个行业方向（欢迎页的一张牌）。"""

    industry: str
    #: 该行业岗位数
    job_count: int
    #: 占全部岗位的比例（0~1，前端环形仪表用）
    share: float
    #: 出现次数最多的薪资区间（众数）；无数据时 None
    salary_range: str | None = None
    #: 等级分布：{"初级": 3, "中级": 5, "高级": 1, "不限": 2}
    level_counts: dict[str, int] = Field(default_factory=dict)
    #: 代表公司（按关联岗位数取前 3）
    top_companies: list[str] = Field(default_factory=list)


class JobOverallFacet(BaseModel):
    """全库整体（欢迎页行业不足 3 张牌时用来补一张真实「全部方向」牌）。"""

    total_jobs: int
    salary_range: str | None = None
    level_counts: dict[str, int] = Field(default_factory=dict)
    top_companies: list[str] = Field(default_factory=list)


class JobFacetsResponse(BaseModel):
    total_jobs: int
    #: P0-2：行业为空的岗位数（不参与 share 分母，显式暴露）
    unclassified_jobs: int = 0
    industries: list[JobIndustryFacet] = Field(default_factory=list)
    overall: JobOverallFacet


__all__ = ["JobIndustryFacet", "JobOverallFacet", "JobFacetsResponse"]
