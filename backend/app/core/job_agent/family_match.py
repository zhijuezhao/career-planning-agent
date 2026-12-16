"""岗位族归口（岗位二级树第二步，2026-12-16）。

把一条招聘归到某个「细分岗位族」（level=2）：同一个细分族下的不同写法
（Web前端 / web前端开发工程师 / 别名「网页前端」）算同一个族，凑够 5 条出
**一份**细分画像，而不是按标题字面各凑各的、永远凑不满。

归口依据（按优先级）：
1. 行上带的 `family_id`（采集目标就是细分族时，暂存/原始行会带上）；
2. 岗位名与细分族 `title` 归一化后完全相等；
3. 岗位名与该细分族 `aliases` 中某一条归一化后完全相等。

都不命中 → 返回 None，调用方按原岗位名分组（保持旧行为，不丢数据、不乱归）。
"""

from __future__ import annotations

from typing import Any

from app.core.dedup_keys import normalise_title

__all__ = [
    "build_family_index",
    "family_for_row",
    "group_family_id",
    "resolve_family",
]

LEVEL_SPECIALTY = 2


def _field(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def build_family_index(families: Any) -> dict[str, dict[int, dict] | dict[str, dict]]:
    """把细分岗位族列表编成索引：`by_id` / `by_key`（名称）/ `by_alias`（别名）。"""
    by_id: dict[int, dict] = {}
    by_key: dict[str, dict] = {}
    by_alias: dict[str, dict] = {}
    for fam in families or []:
        level = _field(fam, "level", LEVEL_SPECIALTY)
        level = LEVEL_SPECIALTY if level is None else int(level)
        if level != LEVEL_SPECIALTY:
            continue  # 大类只是文件夹，不参与招聘归口
        title = str(_field(fam, "title") or "").strip()
        title_key = str(_field(fam, "title_key") or normalise_title(title))
        if not title_key:
            continue
        aliases = [str(a).strip() for a in (_field(fam, "aliases") or []) if str(a).strip()]
        info = {
            "id": _field(fam, "id"),
            "title": title,
            "title_key": title_key,
            "aliases": aliases,
            "industry_code": _field(fam, "industry_code"),
            "parent_id": _field(fam, "parent_id"),
        }
        if info["id"] is not None:
            by_id[info["id"]] = info
        by_key.setdefault(title_key, info)
        for alias in aliases:
            alias_key = normalise_title(alias)
            if alias_key and alias_key != title_key:
                by_alias.setdefault(alias_key, info)
    return {"by_id": by_id, "by_key": by_key, "by_alias": by_alias}


def _is_ascii_alnum(char: str) -> bool:
    return bool(char) and char.isascii() and char.isalnum()


def _loose_hit(title_key: str, key: str) -> bool:
    """包含匹配，但英文/数字边界必须断开（`web前端` 命中 `web前端开发工程师`，
    `java` 不能命中 `javascript开发`）。"""
    if len(key) < 2:
        return False
    start = 0
    while True:
        idx = title_key.find(key, start)
        if idx == -1:
            return False
        before = title_key[idx - 1] if idx > 0 else ""
        after_idx = idx + len(key)
        after = title_key[after_idx] if after_idx < len(title_key) else ""
        if not _is_ascii_alnum(before) and not _is_ascii_alnum(after):
            return True
        start = idx + 1


def resolve_family(title: Any, family_index: dict | None) -> dict | None:
    """按岗位名找细分族：① 名称精确 ② 别名精确 ③ 名称被包含（带英文边界）。

    第③条是为了让「Web前端开发工程师」「高级前端开发」这类常见写法也能归到
    「Web前端」「前端开发」族；按族名长度从长到短匹配，避免短名抢走长名。
    """
    if not family_index or not title:
        return None
    key = normalise_title(str(title))
    if not key:
        return None
    found = family_index["by_key"].get(key)
    if found is not None:
        return found
    found = family_index["by_alias"].get(key)
    if found is not None:
        return found
    candidates = sorted(family_index["by_key"].items(), key=lambda kv: len(kv[0]), reverse=True)
    for fam_key, fam in candidates:
        if _loose_hit(key, fam_key):
            return fam
    return None


def family_for_row(row: Any, family_index: dict | None) -> dict | None:
    """一条招聘行 → 细分族：先认 family_id，再按岗位名/别名找。"""
    if not family_index:
        return None
    fid = _field(row, "family_id")
    if fid is not None:
        found = family_index["by_id"].get(int(fid))
        if found is not None:
            return found
    return resolve_family(_field(row, "title"), family_index)


def group_family_id(group_rows: list[dict]) -> int | None:
    """一个聚合组内命中的细分族 id（组内都归到同一族；没命中就是 None）。"""
    for row in group_rows or []:
        fid = row.get("_family_id")
        if fid is not None:
            return int(fid)
    return None
