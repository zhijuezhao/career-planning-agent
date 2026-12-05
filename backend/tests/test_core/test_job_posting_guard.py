"""岗位入库内容合规防线（2026-12-01）。

覆盖：服务层 upsert 拦截、批量导入行级失败、开关回滚。
"""

from __future__ import annotations

import time

import pytest
from app.config import get_settings
from app.domain.models.job import JobProfile
from app.domain.services.job_persist_service import (
    JobPostingRejected,
    persist_import_rows,
    upsert_job_profile,
)
from sqlalchemy import text

_PREFIX = f"guard_{int(time.time() * 1000)}"


def _bad_title(suffix: str = "bad") -> str:
    return f"{_PREFIX}_{suffix}"


async def _cleanup() -> None:
    """只删本文件造的数据；按子表 → 岗位 → 原始数据的顺序避免外键阻塞。"""
    from app.infrastructure.database import async_session_factory

    async with async_session_factory() as session:
        for table in ("job_match_records", "job_match_embeddings", "job_company_links"):
            await session.execute(
                text(
                    f"DELETE FROM {table} WHERE job_profile_id IN "
                    "(SELECT id FROM job_profiles WHERE title LIKE :p)"
                ),
                {"p": f"{_PREFIX}%"},
            )
        await session.execute(
            text("DELETE FROM job_profiles WHERE title LIKE :p"), {"p": f"{_PREFIX}%"}
        )
        await session.execute(
            text("DELETE FROM job_raw_data WHERE title LIKE :p"), {"p": f"{_PREFIX}%"}
        )
        await session.commit()


@pytest.mark.parametrize(
    "row",
    [
        {"description": "本岗位仅限男性"},
        {"requirements": "要求：仅限男性，能接受出差"},
    ],
    ids=["description", "requirements"],
)
async def test_upsert_rejects_discriminatory_posting(db_session, row):
    with pytest.raises(JobPostingRejected) as exc_info:
        await upsert_job_profile(db_session, {"title": _bad_title(), **row})
    await db_session.rollback()

    message = str(exc_info.value)
    assert "岗位内容不合规" in message
    assert "性别限制" in message
    assert _bad_title() in message
    await _cleanup()


async def test_upsert_allows_normal_posting(db_session):
    profile, created = await upsert_job_profile(
        db_session,
        {
            "title": _bad_title("ok"),
            "description": "负责 Python 后端开发与接口设计。",
            "requirements": "熟悉 FastAPI、SQLAlchemy。",
        },
    )
    await db_session.commit()

    assert created is True
    assert isinstance(profile, JobProfile)
    assert profile.title == _bad_title("ok")
    await _cleanup()


def test_persist_import_rows_counts_and_skips_bad_raw_data():
    """批量导入：违规行只计 failed，不写 job_raw_data。

    用同步测试 + `asyncio.run`：persist 内部的 SAVEPOINT 回滚后，若再把 session
    交给 pytest-asyncio 的 async fixture 收尾，Windows 上会偶发 loop 已关闭的 teardown 错误。
    """
    import asyncio

    rows = [
        {
            "title": _bad_title("ok_row"),
            "description": "负责数据平台开发。",
        },
        {
            "title": _bad_title("bad_row"),
            "description": "本岗位仅限男性。",
        },
    ]

    async def scenario():
        from app.infrastructure.database import async_session_factory

        async with async_session_factory() as session:
            stats = await persist_import_rows(session, rows)
            await session.commit()
            raw_titles = (
                await session.execute(
                    text("SELECT title FROM job_raw_data WHERE title LIKE :p ORDER BY title"),
                    {"p": f"{_PREFIX}%"},
                )
            ).scalars().all()
            profile_count = (
                await session.execute(
                    text("SELECT count(*) FROM job_profiles WHERE title LIKE :p"),
                    {"p": f"{_PREFIX}%"},
                )
            ).scalar_one()
        await _cleanup()
        return stats, raw_titles, profile_count

    stats, raw_titles, profile_count = asyncio.run(scenario())

    assert stats["failed"] == 1
    assert stats["profiles_new"] == 1
    assert stats["raw_written"] == 1
    assert raw_titles == [_bad_title("ok_row")]
    assert profile_count == 1


async def test_guard_disabled_allows_bad_posting(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "job_posting_guard_enabled", False)

    profile, created = await upsert_job_profile(
        db_session,
        {"title": _bad_title("allowed"), "description": "本岗位仅限男性。"},
    )
    await db_session.commit()

    assert created is True
    assert profile.title == _bad_title("allowed")
    await _cleanup()
