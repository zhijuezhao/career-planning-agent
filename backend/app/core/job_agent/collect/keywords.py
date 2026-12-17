"""采集关键词：主岗位名 + 岗位族别名（aliases）。

需求：每个细分岗位族带别名（如「Web前端」→ `["网页前端", "H5前端"]`），
只搜族名会漏掉平台习惯叫法；但别名不能无限扩——每多搜一个词就多一次请求、
多一份风控暴露。所以这里统一收口：
- 主关键词（target.title）永远排第一；
- 别名去空、合并空白、按大小写不敏感去重，跳过和主名相同的；
- 最多再带 `MAX_ALIAS_KEYWORDS` 个别名，单个关键词截到 `MAX_KEYWORD_LEN` 字；
- 适配器拿到的关键词列表共享原有的 `max_pages` / 时间预算 / 每日额度 / 风控停采，
  不因为带别名而突破任何一条保护线。
"""

from __future__ import annotations

from app.core.job_agent.collect.types import CollectTarget

#: 除主名外最多再搜几个别名（再多的请求量会让风控概率明显上升）
MAX_ALIAS_KEYWORDS = 2
#: 单个关键词最大长度（站点搜索框也不接受特别长的串）
MAX_KEYWORD_LEN = 40


def _clean_keyword(raw: object) -> str:
    return " ".join(str(raw or "").split()).strip()[:MAX_KEYWORD_LEN]


def search_keywords(target: CollectTarget, *, max_aliases: int = MAX_ALIAS_KEYWORDS) -> list[str]:
    """返回要搜的关键词列表（主名在前，别名在后，已去重，至少 1 个）。"""
    result: list[str] = []
    seen: set[str] = set()
    candidates: list[object] = [target.title, *(target.aliases or [])]
    limit = 1 + max(0, max_aliases)
    for raw in candidates:
        word = _clean_keyword(raw)
        if not word:
            continue
        key = word.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(word)
        if len(result) >= limit:
            break
    return result


__all__ = ["MAX_ALIAS_KEYWORDS", "MAX_KEYWORD_LEN", "search_keywords"]
