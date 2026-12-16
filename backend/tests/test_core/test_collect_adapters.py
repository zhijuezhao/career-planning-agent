"""F2：薪资、闸门、实习僧解析与适配器注册。"""

from __future__ import annotations

import pytest
from app.config import get_settings
from app.core.job_agent.collect.adapters.boss import BossAdapter
from app.core.job_agent.collect.adapters.registry import JOB_SOURCE_ADAPTERS
from app.core.job_agent.collect.adapters.shixiseng import _parse_detail
from app.core.job_agent.collect.gates import screen
from app.core.job_agent.collect.salary import parse_salary, salary_unit_is_inferred
from app.core.job_agent.collect.types import CollectTarget, RawJobRow, SourceUnavailable


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("150-300/天", (3300, 6600)),
        ("8-12K/月", (8000, 12000)),
        ("1.5-2万/月", (15000, 20000)),
        ("面议", (None, None)),
        (None, (None, None)),
        # 页面没写单位：按数量级推断。≥100 按元，<100 按千元
        ("8-12", (8000, 12000)),
        ("1.5-2.5", (1500, 2500)),
        ("8000-12000", (8000, 12000)),
        ("15-25K·13薪", (15000, 25000)),
        ("150-300元/天", (3300, 6600)),
        ("200-300/天", (4400, 6600)),  # 日结没有单位：按元/天，不能套用“<100 算千元”
        ("80-100/天", (1760, 2200)),  # 日薪低于 100 也一样按元/天
    ],
)
def test_parse_salary(raw, expected):
    assert parse_salary(raw) == expected


@pytest.mark.parametrize(
    ("raw", "inferred"),
    [
        ("8-12", True),
        ("8000-12000", True),
        ("8-12K", False),
        ("1.5-2万", False),
        ("150-300/天", True),
        ("面议", False),
        ("元", False),
        (None, False),
    ],
)
def test_salary_unit_is_inferred_only_when_the_page_omits_the_unit(raw, inferred):
    assert salary_unit_is_inferred(raw) is inferred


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
async def test_boss_without_cookie_is_explicitly_unavailable(monkeypatch):
    """没有任何登录态时必须明说"不可用"，而不是发一坨匿名请求。

    注意：适配器在 `BOSS_COOKIE` 为空时会回落到登录窗口导出的 cookie 文件
    （真机需要），所以这里把回落也打成空——否则本机 `.state/boss_cookies.json`
    存在时这个用例会偷偷跑真实网络请求（实测真的抓了 20 条）。
    """
    from app.core.job_agent.collect.adapters import boss as boss_module

    settings = get_settings()
    if settings.boss_cookie:
        pytest.skip("本机已配置 BOSS_COOKIE，跳过缺 cookie 用例")
    monkeypatch.setattr(boss_module, "cookie_header", lambda: "")
    with pytest.raises(SourceUnavailable):
        await BossAdapter().fetch(
            CollectTarget(task_id=1, industry_code="internet_it", title="前端")
        )
