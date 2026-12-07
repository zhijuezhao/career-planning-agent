"""F2：薪资、闸门、实习僧解析与适配器注册。"""

from __future__ import annotations

import pytest
from app.config import get_settings
from app.core.job_agent.collect.adapters.boss import BossAdapter
from app.core.job_agent.collect.adapters.registry import JOB_SOURCE_ADAPTERS
from app.core.job_agent.collect.adapters.shixiseng import _parse_detail
from app.core.job_agent.collect.gates import screen
from app.core.job_agent.collect.salary import parse_salary
from app.core.job_agent.collect.types import CollectTarget, RawJobRow, SourceUnavailable


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("150-300/天", (3300, 6600)),
        ("8-12K/月", (8000, 12000)),
        ("1.5-2万/月", (15000, 20000)),
        ("面议", (None, None)),
        (None, (None, None)),
    ],
)
def test_parse_salary(raw, expected):
    assert parse_salary(raw) == expected


def test_screen_rejects_short_description_and_bad_domain():
    ok, code, _ = screen(
        RawJobRow(
            title="前端实习生",
            source_url="https://www.shixiseng.com/intern/inn_x",
            source_domain="www.shixiseng.com",
            description="太短",
        )
    )
    assert not ok and code == "desc_too_short"

    ok, code, _ = screen(
        RawJobRow(
            title="前端实习生",
            source_url="https://evil.example/job",
            source_domain="evil.example",
            description=(
                "这是一个足够长的岗位描述，用于通过长度闸门，但仍然因为域名被拒绝。"
                "补充更多描述文字，确保长度超过四十个字符。"
            ),
        )
    )
    assert not ok and code == "domain_not_allowed"


def test_shixiseng_detail_parse():
    text = (
        'g.iname="前端实习生";g.cname="示例公司";g.industry="互联网\\u002F游戏\\u002F软件";'
        'g.salary_desc="150-300\\u002F天";g.minsal="150";g.maxsal="300";'
        'g.address="浙江省\\u002F杭州市\\u002F西湖区";g.endtime="2027-11-19";'
        'g.info="岗位职责：负责前端页面开发与维护，参与需求评审，持续优化用户体验。";'
    )
    row = _parse_detail(
        "inn_test",
        text,
        CollectTarget(task_id=1, industry_code="internet_it", title="前端"),
    )
    assert row is not None
    assert row.title == "前端实习生"
    assert row.company == "示例公司"
    assert row.city == "杭州"
    assert row.salary_min_monthly == 3300
    assert row.salary_max_monthly == 6600
    assert row.employment_type == "实习"


def test_three_sources_registered():
    assert {"shixiseng", "boss", "zhaopin"} <= set(JOB_SOURCE_ADAPTERS)


@pytest.mark.asyncio
async def test_boss_without_cookie_is_explicitly_unavailable():
    settings = get_settings()
    if settings.boss_cookie:
        pytest.skip("本机已配置 BOSS_COOKIE，跳过缺 cookie 用例")
    with pytest.raises(SourceUnavailable):
        await BossAdapter().fetch(
            CollectTarget(task_id=1, industry_code="internet_it", title="前端")
        )
