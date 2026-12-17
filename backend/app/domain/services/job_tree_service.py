"""岗位二级树（2026-12-16）：大类 › 细分的树形汇总与自动归类。

数据口径：
- 树本身存在 `job_families`：`level=1` 是大类（前端开发），`level=2` 是细分（Web前端）；
  细分用 `parent_id` 挂到大类下。存量平铺岗位族是 `level=2, parent_id=None`，
  在树里归到虚拟的「未归类」文件夹，**不会丢**。
- 采集只认 `level=2` 的细分族；大类不参与采集，只用于归拢与后续汇总画像。
- 画像计数：优先按 `job_profiles.family_id`，存量（family_id 为空）按岗位名 + 别名
  归一化后匹配 `title_key`。

不伪造原则：
- 自动归类调用模型失败时抛 `FamilyClassifyError`，由接口给出可读错误；
  不做"猜一个分类硬挂上去"的假归类，未归类的仍然留在「未归类」里。
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

from loguru import logger
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dedup_keys import normalise_title
from app.domain.models.collect import JobFamily
from app.domain.models.job import JobProfile

UNASSIGNED_TITLE = "未归类"
LEVEL_CATEGORY = 1
LEVEL_SPECIALTY = 2


class FamilyClassifyError(RuntimeError):
    """模型不可用 / 输出不可解析；绝不伪造归类结果。"""


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(key, default)
    return getattr(row, key, default)


def _profile_count_for(
    family: Any,
    counts_by_family: dict[int, int],
    counts_by_key: dict[str, int],
) -> int:
    fid = _row_get(family, "id")
    if fid in counts_by_family and counts_by_family[fid] > 0:
        return counts_by_family[fid]
    keys: set[str] = set()
    title_key = _row_get(family, "title_key")
    if title_key:
        keys.add(str(title_key))
    for alias in _row_get(family, "aliases") or []:
        if str(alias).strip():
            keys.add(normalise_title(str(alias)))
    return sum(counts_by_key.get(k, 0) for k in keys)


def build_family_tree(
    families: Iterable[Any],
    *,
    counts_by_family: dict[int, int] | None = None,
    counts_by_key: dict[str, int] | None = None,
    industry_code: str | None = None,
    category_families: set[int] | None = None,
) -> list[dict[str, Any]]:
    """纯函数：岗位族列表 → 树（大类节点带 children；孤儿/未挂的进「未归类」）。

    `category_families`：已经生成过「大类汇总画像」的大类岗位族 id 集合，
    用来给大类节点标 `profile_count=1`（界面显示「已汇总」）。
    """
    counts_by_family = counts_by_family or {}
    counts_by_key = counts_by_key or {}
    category_families = category_families or set()
    rows = list(families)
    categories = [r for r in rows if int(_row_get(r, "level", LEVEL_SPECIALTY) or LEVEL_SPECIALTY) == LEVEL_CATEGORY]
    category_ids = {_row_get(r, "id") for r in categories}

    def specialty_node(row: Any) -> dict[str, Any]:
        return {
            "id": _row_get(row, "id"),
            "title": str(_row_get(row, "title") or ""),
            "level": LEVEL_SPECIALTY,
            "parent_id": _row_get(row, "parent_id"),
            "industry_code": str(_row_get(row, "industry_code") or industry_code or ""),
            "status": str(_row_get(row, "status") or "draft"),
            "aliases": list(_row_get(row, "aliases") or []),
            "sample_target": int(_row_get(row, "sample_target", 5) or 5),
            "priority": int(_row_get(row, "priority", 100) or 100),
            "is_active": bool(_row_get(row, "is_active", True)),
            "is_virtual": False,
            "profile_count": _profile_count_for(row, counts_by_family, counts_by_key),
            "child_count": 0,
            "children": [],
        }

    children_by_parent: dict[int, list[Any]] = {}
    unassigned_rows: list[Any] = []
    for row in rows:
        level = int(_row_get(row, "level", LEVEL_SPECIALTY) or LEVEL_SPECIALTY)
        if level == LEVEL_CATEGORY:
            continue
        parent_id = _row_get(row, "parent_id")
        if parent_id in category_ids:
            children_by_parent.setdefault(parent_id, []).append(row)
        else:
            unassigned_rows.append(row)

    def sort_key(row: Any) -> tuple[int, int]:
        return (int(_row_get(row, "priority", 100) or 100), int(_row_get(row, "id", 0) or 0))

    nodes: list[dict[str, Any]] = []
    for cat in sorted(categories, key=sort_key):
        kids = [specialty_node(r) for r in sorted(children_by_parent.get(_row_get(cat, "id"), []), key=sort_key)]
        nodes.append(
            {
                "id": _row_get(cat, "id"),
                "title": str(_row_get(cat, "title") or ""),
                "level": LEVEL_CATEGORY,
                "parent_id": None,
                "industry_code": str(_row_get(cat, "industry_code") or industry_code or ""),
                "status": str(_row_get(cat, "status") or "approved"),
                "aliases": list(_row_get(cat, "aliases") or []),
                "sample_target": int(_row_get(cat, "sample_target", 5) or 5),
                "priority": int(_row_get(cat, "priority", 100) or 100),
                "is_active": bool(_row_get(cat, "is_active", True)),
                "is_virtual": False,
                # 大类只关心「有没有汇总画像」（0/1），细分画像数量不挂到大类上
                "profile_count": 1 if _row_get(cat, "id") in category_families else 0,
                "child_count": len(kids),
                "children": kids,
            }
        )

    if unassigned_rows:
        kids = [specialty_node(r) for r in sorted(unassigned_rows, key=sort_key)]
        nodes.append(
            {
                "id": None,
                "title": UNASSIGNED_TITLE,
                "level": LEVEL_CATEGORY,
                "parent_id": None,
                "industry_code": str(industry_code or (kids[0]["industry_code"] if kids else "")),
                "status": "approved",
                "aliases": [],
                "sample_target": 5,
                "priority": 10_000,
                "is_active": True,
                "is_virtual": True,
                "profile_count": 0,
                "child_count": len(kids),
                "children": kids,
            }
        )
    return nodes


async def _load_profile_counts(
    session: AsyncSession, families: list[Any]
) -> tuple[dict[int, int], dict[str, int], set[int]]:
    """只统计本行业岗位族相关的画像，并在 SQL 侧按 (family_id, title_key, node_type) 聚合。

    旧实现每次把全表 `job_profiles` 三列拉回 Python 逐行累加；岗位画像变多后
    每次打开岗位树都会全表扫描 + 搬运。现在只查本行业岗位族 id / 标题 / 别名
    命中的行，且聚合后每组只返回一行（查询次数仍为 1）。
    """
    family_ids: set[int] = set()
    keys: set[str] = set()
    for family in families:
        fid = _row_get(family, "id")
        if fid is not None:
            family_ids.add(int(fid))
        title_key = _row_get(family, "title_key")
        if title_key:
            keys.add(str(title_key))
        for alias in _row_get(family, "aliases") or []:
            if alias:
                keys.add(normalise_title(str(alias)))
    if not family_ids and not keys:
        return {}, {}, set()

    conditions = []
    if family_ids:
        conditions.append(JobProfile.family_id.in_(family_ids))
    if keys:
        conditions.append(JobProfile.title_key.in_(keys))
    rows = (
        await session.execute(
            select(
                JobProfile.family_id,
                JobProfile.title_key,
                JobProfile.node_type,
                func.count(),
            )
            .where(or_(*conditions))
            .group_by(JobProfile.family_id, JobProfile.title_key, JobProfile.node_type)
        )
    ).all()
    by_family: dict[int, int] = {}
    by_key: dict[str, int] = {}
    category_families: set[int] = set()
    for family_id, title_key, node_type, count in rows:
        count = int(count or 0)
        if node_type == "category":
            # 大类汇总画像：只标记「已汇总」，不混进细分画像数量
            if family_id is not None:
                category_families.add(int(family_id))
            continue
        if family_id is not None:
            by_family[family_id] = by_family.get(family_id, 0) + count
        if title_key:
            by_key[str(title_key)] = by_key.get(str(title_key), 0) + count
    return by_family, by_key, category_families


async def family_tree(session: AsyncSession, industry_code: str) -> dict[str, Any]:
    """某行业的岗位树（含所有状态；停用/草案在节点字段里标明）。"""
    families = list(
        (
            await session.execute(
                select(JobFamily)
                .where(JobFamily.industry_code == industry_code)
                .order_by(JobFamily.priority, JobFamily.id)
            )
        ).scalars()
    )
    by_family, by_key, category_families = await _load_profile_counts(session, families)
    nodes = build_family_tree(
        families,
        counts_by_family=by_family,
        counts_by_key=by_key,
        industry_code=industry_code,
        category_families=category_families,
    )
    unassigned = sum(node["child_count"] for node in nodes if node["is_virtual"])
    categories = sum(1 for node in nodes if not node["is_virtual"])
    return {
        "total_families": sum(
            1 for f in families if int(f.level or LEVEL_SPECIALTY) == LEVEL_SPECIALTY
        ),
        "categories": categories,
        "unassigned": unassigned,
        "items": nodes,
    }


async def set_family_parent(
    session: AsyncSession, family_id: int, parent_id: int | None
) -> JobFamily:
    """把细分族挂到某大类下；`parent_id=None` 表示移出大类（回到未归类）。"""
    row = await session.get(JobFamily, family_id)
    if row is None:
        raise ValueError("岗位族不存在")
    if parent_id is None:
        row.parent_id = None
        await session.flush()
        return row
    if parent_id == row.id:
        raise ValueError("不能把岗位族挂到自己下面")
    parent = await session.get(JobFamily, parent_id)
    if parent is None:
        raise ValueError("目标大类不存在")
    if int(parent.level or LEVEL_SPECIALTY) != LEVEL_CATEGORY:
        raise ValueError("只能挂到「大类」下面")
    if parent.industry_code != row.industry_code:
        raise ValueError("跨行业的岗位族不能挂在一起")
    if int(row.level or LEVEL_SPECIALTY) == LEVEL_CATEGORY:
        raise ValueError("大类不能再挂到大类下面")
    row.parent_id = parent_id
    await session.flush()
    return row


def _extract_json(text: str) -> dict:
    cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    return json.loads(match.group(0) if match else cleaned)


def _classify_prompt(industry_name: str, titles: list[str]) -> str:
    lines = "\n".join(f"- {t}" for t in titles)
    return (
        "你是招聘岗位分类助手。"
        f"行业：{industry_name or '综合'}。\n"
        "下面是该行业现有的细分岗位族（每个都是一个具体岗位名），请把它们归到 2-8 个「岗位大类」下"
        "（例如前端开发、后端开发、测试、运维、产品、设计、运营、销售……一类）。\n"
        f"{lines}\n"
        "要求：\n"
        "1. 每个大类给一个简短中文名（2-10 字）和常见别名；\n"
        "2. members 只能从上面的岗位名里原样挑选，不要造新岗位名，不要漏掉也不要把同一个岗位放进两个大类；\n"
        "3. 只输出 JSON："
        '{"categories":[{"title":"大类名","aliases":["别名"],"members":["岗位名"]}]}'
    )


def _unique_category_title(title: str, taken_keys: set[str]) -> tuple[str, str] | None:
    """大类名不能和同行业已有岗位族（含细分）重名（唯一约束是 industry_code+title_key）。

    重名时给大类换个后缀（技术研发 → 技术研发大类），**不覆盖/不改名任何细分岗位族**；
    都冲突就返回 None，让这组留在「未归类」。
    """
    for suffix in ("", "大类", "方向", "类"):
        candidate = f"{title}{suffix}"
        key = normalise_title(candidate)
        if key not in taken_keys:
            return candidate, key
    return None


async def auto_classify(session: AsyncSession, industry_code: str) -> dict[str, Any]:
    """让模型把「未归类」的细分岗位族归到新建/已有大类下；失败显式报错，不伪造。"""
    from app.domain.models.collect import IndustryTaxonomy

    industry = (
        await session.execute(
            select(IndustryTaxonomy).where(IndustryTaxonomy.code == industry_code)
        )
    ).scalar_one_or_none()
    if industry is None:
        raise ValueError("行业不存在")

    families = list(
        (
            await session.execute(
                select(JobFamily).where(
                    JobFamily.industry_code == industry_code,
                    JobFamily.is_active.is_(True),
                )
            )
        ).scalars()
    )
    pending = [
        f
        for f in families
        if int(f.level or LEVEL_SPECIALTY) == LEVEL_SPECIALTY and f.parent_id is None
    ]
    if not pending:
        tree = await family_tree(session, industry_code)
        return {
            "created_categories": 0,
            "assigned": 0,
            "remaining": 0,
            "note": "没有未归类的细分岗位族",
            "tree": tree,
        }

    by_key: dict[str, JobFamily] = {}
    for f in pending:
        by_key.setdefault(f.title_key, f)
    titles = [f.title for f in pending]

    try:
        from app.core.llm.gateway import get_llm_gateway

        response = await get_llm_gateway().ainvoke(
            [{"role": "user", "content": _classify_prompt(industry.name, titles)}]
        )
        content = response.content if isinstance(response.content, str) else str(response.content)
        payload = _extract_json(content)
        categories = payload.get("categories") or []
    except Exception as exc:  # noqa: BLE001 - 模型不可用不能伪造归类
        logger.warning(
            "Auto classify families failed | industry={} | error={}", industry_code, exc
        )
        raise FamilyClassifyError(f"模型不可用（{type(exc).__name__}），岗位族保持未归类，可手动挂到大类") from exc

    existing_categories = {
        f.title_key: f
        for f in families
        if int(f.level or LEVEL_SPECIALTY) == LEVEL_CATEGORY
    }
    # 唯一约束 (industry_code, title_key) 跨层级共享：大类名不能撞到已有细分岗位族
    taken_keys: set[str] = {f.title_key for f in families}
    created_categories = 0
    assigned = 0
    used_keys: set[str] = set()

    for item in categories:
        if not isinstance(item, dict):
            continue
        cat_title = str(item.get("title") or "").strip()
        if not cat_title:
            continue
        members_raw = [str(m).strip() for m in (item.get("members") or []) if str(m).strip()]
        members = []
        for m in members_raw:
            key = normalise_title(m)
            row = by_key.get(key)
            if row is None or key in used_keys:
                continue
            used_keys.add(key)
            members.append(row)
        if not members:
            continue

        cat_key = normalise_title(cat_title)
        cat_row = existing_categories.get(cat_key)
        if cat_row is None:
            if cat_key in taken_keys:
                renamed = _unique_category_title(cat_title, taken_keys)
                if renamed is None:
                    logger.warning(
                        "Auto classify skipped colliding category | industry={} | title={}",
                        industry_code,
                        cat_title,
                    )
                    continue
                cat_title, cat_key = renamed
            cat_row = JobFamily(
                industry_code=industry_code,
                title=cat_title,
                title_key=cat_key,
                aliases=[str(a).strip() for a in (item.get("aliases") or []) if str(a).strip()],
                source="llm",
                status="approved",
                level=LEVEL_CATEGORY,
                parent_id=None,
                sample_target=5,
                priority=100,
                is_active=True,
            )
            session.add(cat_row)
            await session.flush()
            existing_categories[cat_key] = cat_row
            taken_keys.add(cat_key)
            created_categories += 1

        for child in members:
            if child.parent_id is None:
                child.parent_id = cat_row.id
                assigned += 1
    await session.flush()

    tree = await family_tree(session, industry_code)
    remaining = sum(
        count
        for node in tree["items"]
        if node["is_virtual"]
        for count in [node["child_count"]]
    )
    note = f"新建 {created_categories} 个大类，归类 {assigned} 个岗位族"
    if remaining:
        note += f"，还有 {remaining} 个未归类"
    return {
        "created_categories": created_categories,
        "assigned": assigned,
        "remaining": remaining,
        "note": note,
        "tree": tree,
    }


async def classify_and_rollup_all(
    session: AsyncSession, *, industry_codes: list[str] | None = None
) -> dict[str, Any]:
    """一键处理：逐个行业「有未归类 → AI 归类」，最后统一重算大类汇总画像。

    - 每个行业包在 savepoint 里：某个行业失败只回滚它自己、记进 `error`，不影响其他行业；
    - 模型不可用（`FamilyClassifyError`）如实记录，该行业岗位族保持未归类，不伪造归类；
    - 归类失败的行业照样参与最后的 rollup（已有大类画像照常更新）。
    """
    from app.domain.models.collect import IndustryTaxonomy
    from app.domain.services.job_category_service import rollup_categories

    query = (
        select(IndustryTaxonomy)
        .where(IndustryTaxonomy.is_active.is_(True))
        .order_by(IndustryTaxonomy.code)
    )
    if industry_codes:
        query = query.where(IndustryTaxonomy.code.in_(industry_codes))
    industries = list((await session.execute(query)).scalars())

    items: list[dict[str, Any]] = []
    total_created = 0
    total_assigned = 0
    failed = 0
    for industry in industries:
        item: dict[str, Any] = {
            "industry_code": industry.code,
            "name": industry.name,
            "created_categories": 0,
            "assigned": 0,
            "remaining": 0,
            "note": "",
            "error": "",
        }
        try:
            async with session.begin_nested():
                result = await auto_classify(session, industry.code)
            item["created_categories"] = int(result.get("created_categories") or 0)
            item["assigned"] = int(result.get("assigned") or 0)
            item["remaining"] = int(result.get("remaining") or 0)
            item["note"] = str(result.get("note") or "")
            total_created += item["created_categories"]
            total_assigned += item["assigned"]
        except Exception as exc:  # noqa: BLE001 - 单行业失败不影响其他行业
            failed += 1
            item["error"] = str(exc)[:200]
            logger.warning(
                "Classify industry failed | industry={} | error={}", industry.code, exc
            )
        items.append(item)

    rollup = await rollup_categories(session)
    await session.flush()
    return {
        "industries": items,
        "total_created": total_created,
        "total_assigned": total_assigned,
        "failed": failed,
        "rollup": rollup,
    }


__all__ = [
    "FamilyClassifyError",
    "LEVEL_CATEGORY",
    "LEVEL_SPECIALTY",
    "UNASSIGNED_TITLE",
    "_unique_category_title",
    "auto_classify",
    "build_family_tree",
    "classify_and_rollup_all",
    "family_tree",
    "set_family_parent",
]
