"""采集闸门（F2）：零 token 规则筛选，失败必须带 reject_code。"""

from __future__ import annotations

from app.core.job_agent.collect.types import RawJobRow

DEFAULT_ALLOWED_DOMAINS = {
    "shixiseng.com",
    "www.shixiseng.com",
    "zhipin.com",
    "www.zhipin.com",
    "zhaopin.com",
    "www.zhaopin.com",
    "fe-api.zhaopin.com",
}

COMPUTER_TITLE_PATTERNS = (
    "开发", "前端", "后端", "java", "python", "c++", "c#", "golang", "go开发",
    "测试", "运维", "算法", "数据", "产品", "ui", "设计", "安全", "网络",
    "嵌入式", "云计算", "数据库", "实施", "技术支持", "it", "软件", "硬件",
    "人工智能", "ai", "大模型", "agent", "程序员", "架构", "研发", "游戏",
)


def is_computer_title(title: str) -> bool:
    text = (title or "").lower()
    return any(word in text for word in COMPUTER_TITLE_PATTERNS)


def screen(row: RawJobRow, allowed_domains: set[str] | None = None) -> tuple[bool, str | None, str | None]:
    """返回 `(通过, reject_code, reject_reason)`。"""
    allowed = allowed_domains or DEFAULT_ALLOWED_DOMAINS
    title = (row.title or "").strip()
    if len(title) < 2:
        return False, "title_empty", "岗位名缺失或过短"
    if len(title) > 60:
        return False, "title_too_long", f"岗位名 {len(title)} 字，超过 60"
    body = f"{row.description or ''}{row.requirements or ''}".strip()
    if len(body) < 40:
        return False, "desc_too_short", f"描述仅 {len(body)} 字，少于 40"
    if row.company and title and row.company.strip() == title:
        return False, "company_is_title", "公司名与岗位名相同"
    if row.source_domain.lower() not in {d.lower() for d in allowed}:
        return False, "domain_not_allowed", f"域名不在白名单: {row.source_domain}"
    if row.salary and not row.salary_min_monthly and "面议" not in row.salary:
        return False, "salary_unparsable", f"薪资无法解析: {row.salary}"
    return True, None, None


__all__ = ["COMPUTER_TITLE_PATTERNS", "DEFAULT_ALLOWED_DOMAINS", "is_computer_title", "screen"]
