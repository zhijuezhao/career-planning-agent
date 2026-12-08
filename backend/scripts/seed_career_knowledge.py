r"""职业知识库冷启动：从 job_profiles 聚合生成 career_knowledge。

设计决策（对应课堂讨论的三点）：
1. 粒度：按 title_key 聚合（同一岗位的多条原始数据合并成一条画像），
   再做 category 岗位族划分 —— 族用于过滤，岗位用于精准召回。
2. content：陈述句（给 embedding）+ 显式技能词（给 jieba/BM25）。
   indexer 里 search_text 由 build_search_text(title, content) 派生，
   所以技能词必须出现在 content 里，关键词路才命中得了。
3. 幂等：index_knowledge 按 title 去重，跑第二遍自动 skipped。

用法：
    cd D:\code\Qoder\student job agent\backend
    D:\python\python.exe scripts\seed_career_knowledge.py --dry-run   # 只看要写什么
    D:\python\python.exe scripts\seed_career_knowledge.py             # 真写库
"""

from __future__ import annotations

import argparse
import asyncio
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.core.rag.indexer import KnowledgeInput, index_knowledge  # noqa: E402
from app.domain.models.job import JobProfile  # noqa: E402
from loguru import logger  # noqa: E402
from sqlalchemy import select  # noqa: E402

# 测试数据特征：title_key 以 _<10 位时间戳> 结尾
_TEST_DATA = re.compile(r"_\d{10}$")

#: 岗位族归类（顺序敏感，先命中先归）
CATEGORY_RULES: list[tuple[str, list[str]]] = [
    ("技术开发", ["java", "c/c++", "c++", "前端", "后端", "python", "golang",
                  "全栈", "算法", "大数据", "android", "ios", "嵌入式", "开发"]),
    ("测试质量", ["测试", "质检", "质量"]),
    ("运维实施", ["实施", "运维", "技术支持", "网络工程", "硬件"]),
    ("产品设计", ["产品", "设计", "ux", "ui"]),
    ("运营市场", ["运营", "推广", "营销", "广告", "内容", "新媒体"]),
    ("销售商务", ["销售", "bd", "客户", "商务", "招商", "渠道"]),
    ("客服支持", ["客服", "售后"]),
    ("人力行政", ["招聘", "猎头", "人力", "行政", "档案", "资料", "总助", "助理"]),
    ("财务法务", ["财务", "会计", "法务", "律师", "专利", "知识产权"]),
    ("翻译语言", ["翻译", "日语", "英语"]),
    ("项目管理", ["项目经理", "项目专员", "招投标", "储备干部", "管培生", "储备经理"]),
]


def classify(title: str) -> str:
    low = title.lower()
    for name, keys in CATEGORY_RULES:
        if any(k in low for k in keys):
            return name
    return "其他"


def _tags(row: JobProfile) -> list[str]:
    raw = row.hard_skills
    if not isinstance(raw, dict):
        return []
    out: list[str] = []
    for key in ("tags", "bonus_tags"):
        value = raw.get(key)
        if isinstance(value, list):
            out.extend(str(v) for v in value if v)
    return out


def _postings(row: JobProfile) -> int:
    raw = row.hard_skills
    if isinstance(raw, dict):
        try:
            return int(raw.get("postings") or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def _render(value: object) -> str:
    """把 jsonb 字段渲染成可读文本（dict/list 不能直接 str，否则出现 {'trend': ...}）。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        parts = [str(v).strip() for v in value.values() if isinstance(v, str) and str(v).strip()]
        return "，".join(parts)
    if isinstance(value, list):
        return "、".join(str(v) for v in value if str(v).strip())
    return str(value).strip()


def merge_group(title: str, rows: list[JobProfile]) -> KnowledgeInput:
    """同一 title_key 的多条记录 → 一条知识条目。"""
    category = classify(title)

    # 技能：全部并集（保序去重）
    skills: list[str] = []
    seen: set[str] = set()
    for row in sorted(rows, key=_postings, reverse=True):
        for tag in _tags(row):
            key = tag.lower()
            if key not in seen:
                seen.add(key)
                skills.append(tag)

    # 摘要取最长的一条（信息量最大）
    summary = max((r.summary or "" for r in rows), key=len, default="")

    salary = next((_render(r.salary_range) for r in rows if _render(r.salary_range)), None)
    edu = next((_render(r.education_requirement) for r in rows if _render(r.education_requirement)), None)
    career_path = next((_render(r.career_path) for r in rows if _render(r.career_path)), None)
    outlook = next((_render(r.outlook) for r in rows if _render(r.outlook)), None)
    total_postings = sum(_postings(r) for r in rows)

    lines = [f"{title}岗位（{category}）"]
    if summary:
        lines.append(summary)
    if skills:
        lines.append("核心技能要求：" + "、".join(skills[:12]))
    # summary 里通常已经写了薪资/学历，避免同一段重复两遍
    if salary and "薪" not in summary:
        lines.append(f"薪资范围：{salary}")
    if edu and "学历" not in summary:
        lines.append(f"学历要求：{edu}")
    if career_path and career_path not in summary:
        lines.append(f"成长路径：{career_path}")
    if outlook and outlook not in summary:
        lines.append(f"行业前景：{outlook}")
    if total_postings > 1:
        lines.append(f"（该画像由 {total_postings} 条招聘数据聚合而成）")

    return KnowledgeInput(
        title=title,
        content="。".join(line.rstrip("。") for line in lines) + "。",
        category=category,
        metadata={
            "title_key": title,
            "sources": len(rows),
            "postings": total_postings,
            "skills": skills[:20],
        },
    )


async def load_items() -> tuple[list[KnowledgeInput], int]:
    from app.infrastructure.database import async_session_factory

    async with async_session_factory() as session:
        rows = (await session.execute(select(JobProfile))).scalars().all()

    clean = [r for r in rows if not _TEST_DATA.search(str(r.title_key or ""))]
    dropped = len(rows) - len(clean)

    groups: dict[str, list[JobProfile]] = {}
    for row in clean:
        key = str(row.title_key or row.title or "").strip()
        if not key:
            continue
        groups.setdefault(key, []).append(row)

    # title 用组内最"正规"的写法（优先非全小写）
    items = []
    for key, group in sorted(groups.items()):
        display = max((r.title for r in group), key=lambda t: (t != t.lower(), len(t)))
        items.append(merge_group(display, group))
    return items, dropped


async def main() -> None:
    parser = argparse.ArgumentParser(description="从 job_profiles 冷启动 career_knowledge")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写库")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 条（调试用）")
    args = parser.parse_args()

    items, dropped = await load_items()
    if args.limit:
        items = items[: args.limit]

    logger.info("聚合完成 | 生成={} | 过滤测试数据={}", len(items), dropped)

    if args.dry_run:
        for item in items[:5]:
            print("\n" + "=" * 70)
            print(f"title    : {item.title}")
            print(f"category : {item.category}")
            print(f"content  : {item.content[:300]}")
        print(f"\n... 共 {len(items)} 条（--dry-run，未写库）")
        return

    stats = await index_knowledge(items, batch_size=5)
    print(f"\n入库结果：{stats}")


if __name__ == "__main__":
    asyncio.run(main())
