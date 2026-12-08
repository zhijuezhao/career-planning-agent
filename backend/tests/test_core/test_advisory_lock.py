"""P52 并发锁（2026-11-17）：同一份简历的并发重复解析互斥。

这组用例只用**锁原语**（不跑上传链路）：验证"拿不到 → 拿不到 → 释放后能拿到"，
也就是"不会因为异常/提前返回把锁泄漏到连接池"这个最贵的坑。
"""

from __future__ import annotations

from app.utils.advisory_lock import (
    parse_lock_key,
    release_parse_lock,
    try_acquire_parse_lock,
)

#: 用不会与真实用户冲突的 id（测试连的是开发库）
_TEST_USER = 990001


def test_lock_key_is_deterministic_and_distinct():
    assert parse_lock_key(1, "abc") == parse_lock_key(1, "abc")
    assert parse_lock_key(1, "abc") != parse_lock_key(2, "abc")
    assert parse_lock_key(1, "abc") != parse_lock_key(1, "abd")


async def test_lock_is_exclusive_and_releasable():
    key = "s3-lock-exclusive"
    first = await try_acquire_parse_lock(_TEST_USER, key)
    assert first is not None
    try:
        # 第二个连接拿同一把锁 → 必须失败（这正是"并发重复解析"被挡住的原因）
        second = await try_acquire_parse_lock(_TEST_USER, key)
        assert second is None
    finally:
        await release_parse_lock(first, _TEST_USER, key)

    # 释放后能再拿到：证明 unlock 打到正确的会话上、没有泄漏到连接池
    third = await try_acquire_parse_lock(_TEST_USER, key)
    assert third is not None
    await release_parse_lock(third, _TEST_USER, key)


async def test_different_keys_do_not_block_each_other():
    key_a = "s3-lock-a"
    key_b = "s3-lock-b"
    lock_a = await try_acquire_parse_lock(_TEST_USER, key_a)
    lock_b = await try_acquire_parse_lock(_TEST_USER, key_b)
    assert lock_a is not None and lock_b is not None
    await release_parse_lock(lock_a, _TEST_USER, key_a)
    await release_parse_lock(lock_b, _TEST_USER, key_b)
