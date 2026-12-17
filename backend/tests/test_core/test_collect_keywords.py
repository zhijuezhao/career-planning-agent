"""采集关键词（主名 + 岗位族 aliases）：去重截断 + 适配器共享页数上限。"""

from __future__ import annotations

import pytest
from app.core.job_agent.collect.keywords import (
    MAX_ALIAS_KEYWORDS,
    MAX_KEYWORD_LEN,
    search_keywords,
)
from app.core.job_agent.collect.types import CollectTarget


def _target(title: str = "Web前端", aliases: list[str] | None = None, **kw) -> CollectTarget:
    return CollectTarget(
        task_id=1,
        industry_code="internet_it",
        title=title,
        aliases=aliases or [],
        **kw,
    )


def test_search_keywords_title_first_and_aliases_deduped():
    keywords = search_keywords(_target("Web前端", ["  网页前端 ", "web前端", "", "H5前端"]))
    # 别名去空白、大小写不敏感去重，最多带 MAX_ALIAS_KEYWORDS 个
    assert keywords[0] == "Web前端"
    assert keywords == ["Web前端", "网页前端", "H5前端"][: 1 + MAX_ALIAS_KEYWORDS]


def test_search_keywords_caps_alias_count_and_length():
    long_alias = "超长别名" * 30
    keywords = search_keywords(
        _target("前端", ["别名一", "别名二", "别名三", long_alias])
    )
    assert len(keywords) == 1 + MAX_ALIAS_KEYWORDS
    assert all(len(word) <= MAX_KEYWORD_LEN for word in keywords)
    # 没有主名时也至少能把别名当关键词，不返回空列表
    assert search_keywords(_target("", ["会计"])) == ["会计"]
    assert search_keywords(_target("   ", [])) == []


class _FakeResp:
    def __init__(self, items: list[dict]) -> None:
        self.status_code = 200
        self._items = items

    def json(self) -> dict:
        return {"code": 0, "zpData": {"jobList": self._items}}


class _FakeClient:
    def __init__(self, by_query: dict[str, list[dict]], calls: list[dict]) -> None:
        self._by_query = by_query
        self._calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc) -> bool:
        return False

    async def get(self, _url, *, params=None, headers=None, timeout=None):
        self._calls.append(dict(params or {}))
        return _FakeResp(self._by_query.get(params["query"], []))


def _item(jid: str, name: str) -> dict:
    return {
        "jobName": name,
        "salaryDesc": "10-15K",
        "encryptJobId": jid,
        "brandName": "示例公司",
        "cityName": "广州",
        "brandIndustry": "互联网",
        "jobDescription": "负责网页开发与维护，熟悉前端基础。",
        "skills": "HTML/CSS",
        "jobLabels": [],
    }


@pytest.mark.asyncio
async def test_boss_adapter_searches_aliases_and_shares_page_cap(monkeypatch):
    from app.core.job_agent.collect.adapters import boss as boss_module

    calls: list[dict] = []
    by_query = {
        "Web前端": [_item("a1", "Web前端开发")],
        # 第二个关键词搜到已见过的 a1（应按 URL 去重）和一个新岗位 b2
        "网页前端": [_item("a1", "Web前端开发"), _item("b2", "网页前端工程师")],
        "H5前端": [_item("c3", "不该被搜到")],
    }
    monkeypatch.setattr(boss_module, "cookie_header", lambda: "bd=1")
    monkeypatch.setattr(
        boss_module.httpx,
        "AsyncClient",
        lambda **_kw: _FakeClient(by_query, calls),
    )

    target = _target(
        "Web前端",
        ["网页前端", "H5前端"],
        max_items=5,
        max_pages=2,
    )
    rows = await boss_module.BossAdapter().fetch(target)

    # 两个关键词共用 max_pages=2 的总页数：第一个词 1 页 + 别名 1 页，H5前端 不再发请求
    assert [call["query"] for call in calls] == ["Web前端", "网页前端"]
    assert all(call["page"] == 1 for call in calls)
    # 两个关键词返回的同一个岗位只留一条
    assert [row.source_url.rsplit("/", 1)[-1] for row in rows] == ["a1.html", "b2.html"]
    assert [row.raw_payload["keyword"] for row in rows] == ["Web前端", "网页前端"]
