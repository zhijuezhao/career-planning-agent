"""采集层公共类型（F2）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


class SourceUnavailable(RuntimeError):
    """适配器缺少 key/cookie 或依赖不可用。"""


class SourceBlocked(RuntimeError):
    """目标站点返回验证码/风控/403；不重试、不绕过。"""


@dataclass(slots=True)
class CollectTarget:
    task_id: int
    industry_code: str
    title: str
    family_id: int | None = None
    aliases: list[str] = field(default_factory=list)
    city: str = "全国"
    max_items: int = 20
    max_pages: int = 3
    urls: list[str] = field(default_factory=list)
    checkpoint: dict | None = None


@dataclass(slots=True)
class RawJobRow:
    title: str
    source_url: str
    source_domain: str
    company: str | None = None
    city: str | None = None
    salary: str | None = None
    salary_min_monthly: int | None = None
    salary_max_monthly: int | None = None
    industry: str | None = None
    industry_code: str | None = None
    description: str | None = None
    requirements: str | None = None
    posted_at: datetime | None = None
    expire_at: datetime | None = None
    employment_type: str = "全职"
    raw_payload: dict = field(default_factory=dict)


__all__ = [
    "CollectTarget",
    "RawJobRow",
    "SourceBlocked",
    "SourceUnavailable",
]
