"""清理开发/测试库里的测试数据，并把所有业务表的整数 ID 重排为 1..N。

用法（在 backend 目录）：
    python scripts/cleanup_test_data.py
    python scripts/cleanup_test_data.py --dry-run

口径：
- 用户：只保留真实管理员 s7admin（本机开发库唯一真实账号），其余用户及其
  chat/resume/snapshot/report/task/match 记录全部删除。
- 岗位：删除标题命中测试模式的岗位（测试%/ensjobs/title 末尾 10 位以上时间戳），
  以及它们的 embedding 和孤儿公司。
- 原始数据：删除 title/company 末尾带 10 位以上时间戳的测试行。
- 导入任务：开发库里的 data_import_jobs 全部来自测试，直接清空（保留真实导入需另做表标记）。
- 重编号：对每张单列 bigint/integer 主键 `id` 的表，按 id 顺序重排为 1..N，
  同步所有引用它的外键，并重置序列；student_profiles 的主键是 user_id，随 users 一起重排。

跑测试后再执行本脚本，即可恢复「ID 从 1 连续递增、无测试残留」。
"""

from __future__ import annotations

import argparse
import asyncio
import os

import asyncpg

KEEP_USERNAME = "s7admin"
JOB_TEST_PATTERN = "(title LIKE '测试%' OR title LIKE '%ensjobs%' OR title ~ '[0-9]{10,}$')"
ID_OFFSET = 1_000_000


def _dsn() -> str:
    raw = os.environ.get("DATABASE_URL") or (
        "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/career_planning"
    )
    return raw.replace("postgresql+asyncpg://", "postgresql://")


def q(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


async def _fk_rows(conn: asyncpg.Connection, table: str):
    """返回引用 table(id) 的所有外键：(child, child_column, conname, definition)。"""
    return await conn.fetch(
        """
        SELECT n.nspname || '.' || c.relname AS child,
               a.attname AS child_column,
               con.conname,
               pg_get_constraintdef(con.oid) AS definition
          FROM pg_constraint con
          JOIN pg_class c ON c.oid = con.conrelid
          JOIN pg_namespace n ON n.oid = c.relnamespace
          JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = con.conkey[1]
          JOIN pg_attribute pa ON pa.attrelid = con.confrelid AND pa.attnum = con.confkey[1]
         WHERE con.contype = 'f'
           AND con.confrelid = (
               SELECT cl.oid FROM pg_class cl
                JOIN pg_namespace nn ON nn.oid = cl.relnamespace
                WHERE nn.nspname = 'public' AND cl.relname = $1
           )
           AND pa.attname = 'id'
           AND array_length(con.conkey, 1) = 1
        """,
        table,
    )


async def _drop_fk(conn: asyncpg.Connection, fk) -> None:
    await conn.execute(f'ALTER TABLE {fk["child"]} DROP CONSTRAINT {q(fk["conname"])}')


async def _add_fk(conn: asyncpg.Connection, fk) -> None:
    await conn.execute(
        f'ALTER TABLE {fk["child"]} ADD CONSTRAINT {q(fk["conname"])} {fk["definition"]}'
    )


async def _renumber_users(conn: asyncpg.Connection) -> None:
    """users.id 从 1073 变 1 等；student_profiles 的 PK 是 user_id，要单独处理。"""
    user_fks = await _fk_rows(conn, "users")
    profile_fk = await conn.fetchrow(
        """
        SELECT n.nspname || '.' || c.relname AS child,
               a.attname AS child_column,
               con.conname,
               pg_get_constraintdef(con.oid) AS definition
          FROM pg_constraint con
          JOIN pg_class c ON c.oid = con.conrelid
          JOIN pg_namespace n ON n.oid = c.relnamespace
          JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = con.conkey[1]
         WHERE con.contype = 'f'
           AND con.conname = 'profile_snapshots_profile_id_fkey'
        """
    )

    for fk in user_fks:
        await _drop_fk(conn, fk)
    if profile_fk:
        await _drop_fk(conn, profile_fk)

    await conn.execute(
        "CREATE TEMP TABLE _user_map AS "
        "SELECT id AS old_id, row_number() OVER (ORDER BY id) AS new_id FROM users"
    )

    # 所有直接引用 users.id 的列
    for fk in user_fks:
        await conn.execute(
            f'UPDATE {fk["child"]} c SET {q(fk["child_column"])} = m.new_id '
            f'FROM _user_map m WHERE c.{q(fk["child_column"])} = m.old_id'
        )
    # student_profiles.profile_id 的值就是 user_id，同样走 user_map
    if profile_fk:
        await conn.execute(
            f'UPDATE {profile_fk["child"]} c SET {q(profile_fk["child_column"])} = m.new_id '
            f'FROM _user_map m WHERE c.{q(profile_fk["child_column"])} = m.old_id'
        )

    await conn.execute(f"UPDATE users SET id = id + {ID_OFFSET}")
    await conn.execute(
        f"UPDATE users u SET id = m.new_id FROM _user_map m "
        f"WHERE u.id = m.old_id + {ID_OFFSET}"
    )
    await conn.execute("DROP TABLE _user_map")

    for fk in user_fks:
        await _add_fk(conn, fk)
    if profile_fk:
        await _add_fk(conn, profile_fk)

    await _reset_sequence(conn, "users")


async def _reset_sequence(conn: asyncpg.Connection, table: str) -> None:
    seq = await conn.fetchval("SELECT pg_get_serial_sequence($1, 'id')", f"public.{table}")
    if not seq:
        return
    row = await conn.fetchrow(
        f"SELECT COALESCE(MAX(id), 1) AS max_id, COUNT(*) AS n FROM {q(table)}"
    )
    await conn.execute(
        "SELECT setval($1, $2, $3)", seq, row["max_id"], row["n"] > 0
    )


async def _renumber_table(conn: asyncpg.Connection, table: str) -> None:
    fks = await _fk_rows(conn, table)
    for fk in fks:
        await _drop_fk(conn, fk)

    await conn.execute(
        f"CREATE TEMP TABLE _id_map AS "
        f"SELECT id AS old_id, row_number() OVER (ORDER BY id) AS new_id FROM {q(table)}"
    )
    await conn.execute(f"UPDATE {q(table)} SET id = id + {ID_OFFSET}")
    await conn.execute(
        f"UPDATE {q(table)} t SET id = m.new_id FROM _id_map m "
        f"WHERE t.id = m.old_id + {ID_OFFSET}"
    )

    for fk in fks:
        await conn.execute(
            f'UPDATE {fk["child"]} c SET {q(fk["child_column"])} = m.new_id '
            f'FROM _id_map m WHERE c.{q(fk["child_column"])} = m.old_id'
        )
        await _add_fk(conn, fk)

    await conn.execute("DROP TABLE _id_map")
    await _reset_sequence(conn, table)


async def _id_tables(conn: asyncpg.Connection) -> list[str]:
    rows = await conn.fetch(
        """
        SELECT c.relname
          FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
          JOIN pg_index i ON i.indrelid = c.oid AND i.indisprimary
          JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = ANY(i.indkey)
         WHERE n.nspname = 'public'
           AND c.relkind = 'r'
           AND i.indnatts = 1
           AND a.attname = 'id'
           AND a.atttypid IN ('int4'::regtype, 'int8'::regtype)
         ORDER BY c.relname
        """
    )
    return [r["relname"] for r in rows]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.parse_args()

    conn = await asyncpg.connect(_dsn())
    try:
        async with conn.transaction():
            before = {}
            for table in ("users", "job_profiles", "job_raw_data", "companies",
                          "profile_snapshots", "report_records", "resumes", "data_import_jobs",
                          "agent_tasks"):
                before[table] = await conn.fetchval(f"SELECT count(*) FROM {q(table)}")

            # 1) 测试用户：先删 NO ACTION 的 chat/resume，再删 users（其余 FK 带 cascade）
            await conn.execute(
                """
                DELETE FROM chat_messages
                 WHERE session_id IN (
                   SELECT id FROM chat_sessions
                    WHERE user_id IN (SELECT id FROM users WHERE username <> $1))
                """, KEEP_USERNAME,
            )
            await conn.execute(
                """
                DELETE FROM chat_sessions
                 WHERE user_id IN (SELECT id FROM users WHERE username <> $1)
                """, KEEP_USERNAME,
            )
            await conn.execute(
                "DELETE FROM resumes WHERE user_id IN (SELECT id FROM users WHERE username <> $1)",
                KEEP_USERNAME,
            )
            await conn.execute("DELETE FROM users WHERE username <> $1", KEEP_USERNAME)

            # 2) 测试岗位：先删无 cascade 的 embedding，再删岗位（links/records cascade）
            await conn.execute(
                f"""
                DELETE FROM job_match_embeddings
                 WHERE job_profile_id IN (SELECT id FROM job_profiles WHERE {JOB_TEST_PATTERN})
                """
            )
            await conn.execute(f"DELETE FROM job_profiles WHERE {JOB_TEST_PATTERN}")
            # 3) 没有关联任何岗位的公司
            await conn.execute(
                "DELETE FROM companies c WHERE NOT EXISTS "
                "(SELECT 1 FROM job_company_links l WHERE l.company_id = c.id)"
            )
            # 4) 原始数据里的测试行（标题/公司以 10 位以上时间戳结尾）
            await conn.execute(
                "DELETE FROM job_raw_data "
                "WHERE title ~ '[0-9]{10,}$' OR company ~ '[0-9]{10,}$'"
            )
            # 5) 开发库导入任务全部来自测试
            await conn.execute("DELETE FROM data_import_jobs")
            # 5.1) F0 验收/测试产生的 noop 任务（真实采集任务不应使用这些 task_key）
            await conn.execute(
                """
                DELETE FROM agent_task_steps
                 WHERE task_id IN (
                   SELECT id FROM agent_tasks
                    WHERE task_key LIKE 'noop-%'
                       OR task_key LIKE 'api-noop-%'
                       OR task_key LIKE 'test_%'
                 )
                """
            )
            await conn.execute(
                """
                DELETE FROM agent_tasks
                 WHERE task_key LIKE 'noop-%'
                    OR task_key LIKE 'api-noop-%'
                    OR task_key LIKE 'test_%'
                """
            )
            # 5.2) 开发库里非 BossHunter 的 job_collect 任务视为采集验收产物；
            # BossHunter sidecar 导入的是用户真实数据，默认保留。
            await conn.execute(
                """
                DELETE FROM collect_staging
                 WHERE task_id IN (
                   SELECT id FROM agent_tasks
                    WHERE task_type = 'job_collect'
                      AND coalesce(adapter, '') <> 'bosshunter'
                 )
                """
            )
            await conn.execute(
                """
                DELETE FROM agent_task_steps
                 WHERE task_id IN (
                   SELECT id FROM agent_tasks
                    WHERE task_type = 'job_collect'
                      AND coalesce(adapter, '') <> 'bosshunter'
                 )
                """
            )
            await conn.execute(
                """
                DELETE FROM agent_tasks
                 WHERE task_type = 'job_collect'
                   AND coalesce(adapter, '') <> 'bosshunter'
                """
            )

            # 6) 重编号：users 先（student_profiles 主键=user_id），再其余 id 表
            await _renumber_users(conn)
            for table in await _id_tables(conn):
                await _renumber_table(conn, table)

            after = {}
            for table in before:
                after[table] = await conn.fetchval(f"SELECT count(*) FROM {q(table)}")

            print("before:", before)
            print("after :", after)

        # 校验：所有 id 表按 id 排序后应等于 1..N
        problems = []
        for table in await _id_tables(conn):
            row = await conn.fetchrow(
                f"SELECT COUNT(*) AS n, MIN(id) AS lo, MAX(id) AS hi FROM {q(table)}"
            )
            if row["n"] and (row["lo"] != 1 or row["hi"] != row["n"]):
                problems.append((table, dict(row)))
        if problems:
            raise SystemExit(f"ID 连续校验失败: {problems}")
        print("ID 连续性校验通过：每张 id 表均为 1..N")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
