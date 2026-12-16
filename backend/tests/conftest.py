import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import app.infrastructure.database as app_db
import pytest
import pytest_asyncio
from app.config import get_settings
from app.infrastructure.database import get_db
from fastapi.testclient import TestClient
from sqlalchemy import bindparam, delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

settings = get_settings()

test_engine = create_async_engine(
    settings.database_url,
    poolclass=NullPool,
)
test_session_factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)

# ── ⚠ 必须在 `import app.main` 之前替换应用侧的引擎/工厂（2026-10-09 CI 修复）──────
# 生产代码的 `async_session_factory` 是**池化**的（pool_size=20）。测试里有很多
# `asyncio.run(...)` 辅助函数、后台任务与工具类各自在**临时事件循环**里取 session，
# 池化的连接会被跨 loop 复用 —— 典型报错：
#   RuntimeError: ... got Future ... attached to a different loop
#   （CI 实测：tests/test_core/test_score_deriver.py::test_tool_ainvoke_writes_to_db）
# 在 app.main 导入**之前**把模块属性换成 NullPool 版本，这样**所有**
# `from app.infrastructure.database import async_session_factory`（模块级导入，如
# job_matcher / report_service / score_deriver）拿到的都是每连接一个 session 的版本，
# 与事件循环再无耦合。仅测试期生效，不改生产行为。
app_db.engine = test_engine
app_db.async_session_factory = test_session_factory

from app.main import app  # noqa: E402  （必须在上面替换之后导入，故不在文件顶部）


async def override_get_db():
    async with test_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


app.dependency_overrides[get_db] = override_get_db


@pytest.fixture(autouse=True)
def reset_rate_limiters():
    """安全整改 F8：每个用例前清空进程内登录/注册/上传限流计数。

    否则同一测试进程里几百个注册请求会互相挤占配额（限流是全局单例）。
    """
    from app.core.rate_limit import reset_all_limiters

    reset_all_limiters()
    yield
    reset_all_limiters()


@pytest.fixture(scope="module")
def client():
    """模块级 TestClient。

    ⚠ 必须用 `with`（2026-10-09 CI 修复）：只有上下文管理器里 TestClient 才复用
    **同一个事件循环**；否则每个请求各起一个 loop，而 app 的池化 asyncpg 连接会被
    跨 loop 复用 → teardown 报
    `got Future ... attached to a different loop`（Linux CI 与 Windows 实测都会）。
    """
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def authed_user(client):
    """注册+登录一个唯一用户，设置 Bearer 头，返回 user 对象（含 id）。"""
    uname = f"journey_{int(time.time() * 1000)}"
    reg = client.post("/api/v1/auth/register", json={
        "username": uname,
        "password": "journey123",
    })
    assert reg.status_code == 201, reg.text
    user = reg.json()
    assert "id" in user

    login = client.post("/api/v1/auth/login", json={
        "username": uname,
        "password": "journey123",
    })
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]

    client.headers["Authorization"] = f"Bearer {token}"
    # 注意：pytest 模块没有 SimpleNamespace，必须用标准库 types.SimpleNamespace
    # （原写法 `pytest.SimpleNamespace` 会让所有依赖 authed_user 的测试在 setup 阶段
    #  报 AttributeError，2026-09-18 修复）
    return SimpleNamespace(id=user["id"], username=user["username"])


@pytest_asyncio.fixture
async def db_session():
    """新开一个 async session（连 dev DB），供测试直接构造行。

    ⚠️ 必须用 conftest 的 `test_session_factory`（**NullPool**），不能用应用的池化
    `async_session_factory` —— 后者会把 asyncpg 连接留在连接池里，而 pytest-asyncio 每个
    用例一个事件循环，连接在下一个 loop 里复用时 Windows 上**必现**
    `RuntimeError: Event loop is closed`（实测：`test_journey_status.py` 稳定报
    teardown ERROR）。这正是本文件 §"Admin 测试共享 fixture" 记的那个坑，只是
    `db_session` 当时漏改了。
    """
    async with test_session_factory() as session:
        yield session


# ── Admin 测试共享 fixture（S1：消灭 event-loop ERROR）─────────────────────────
# 背景：原先 11 个 test_admin_*.py 各自用 asyncio.new_event_loop() + loop.close()
# 做"注册后提权为 admin"；其中 4 个文件用的是应用的【池化】引擎
# async_session_factory，asyncpg 连接会留在池里，临时 loop 关闭后被下一个 loop
# 复用 → Windows 下必现 "Event loop is closed"。
# 现统一为：conftest 的 test_session_factory（NullPool）+ asyncio.run()。


def _unique_username(prefix: str, module_name: str) -> str:
    """模块级唯一用户名（注意用户名上限 50 字符）。"""
    short = module_name.split(".")[-1].replace("test_admin_", "")
    return f"{prefix}_{short}_{int(time.time() * 1000)}"


def _register(client: TestClient, username: str, password: str) -> None:
    resp = client.post("/api/v1/auth/register", json={"username": username, "password": password})
    assert resp.status_code == 201, resp.text


def _login(client: TestClient, username: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


async def _set_role(username: str, role: str) -> None:
    async with test_session_factory() as session:
        await session.execute(
            text("UPDATE users SET role = :role WHERE username = :u"),
            {"role": role, "u": username},
        )
        await session.commit()


async def _fetch_user_id(username: str) -> int:
    async with test_session_factory() as session:
        result = await session.execute(
            text("SELECT id FROM users WHERE username = :u"), {"u": username}
        )
        return result.scalar_one()


@pytest.fixture(scope="module")
def admin_credentials(client, request) -> tuple[str, str]:
    """模块级管理员账号 (用户名, 密码)：注册 -> 提权 admin。

    S2 起单独提供：管理员登录用例需要明文凭据，而不只是 token。
    """
    uname = _unique_username("admin", request.module.__name__)
    password = "admin123456"
    _register(client, uname, password)
    asyncio.run(_set_role(uname, "admin"))
    return uname, password


@pytest.fixture(scope="module")
def admin_token(client, admin_credentials) -> str:
    """模块级管理员 token：注册 -> 提权 admin -> 登录。"""
    uname, password = admin_credentials
    return _login(client, uname, password)


@pytest.fixture(scope="module")
def student_credentials(client, request) -> tuple[str, str]:
    """模块级普通学生账号 (用户名, 密码)：S2 起供「学生登录 admin 被拒」用例复用。"""
    uname = _unique_username("student", request.module.__name__)
    password = "student123456"
    _register(client, uname, password)
    return uname, password


@pytest.fixture(scope="module")
def student_token(client, student_credentials) -> str:
    """模块级普通学生 token（用于 403 越权用例）。"""
    uname, password = student_credentials
    return _login(client, uname, password)


@pytest.fixture(scope="module")
def other_user_id(client, request) -> int:
    """再注册一个普通用户并返回其 id（test_admin_auth 越权用例使用）。"""
    uname = _unique_username("other", request.module.__name__)
    _register(client, uname, "other123456")
    return asyncio.run(_fetch_user_id(uname))


# ── 「保证库非空」的共享实现 ────────────────────────────────────────────────────
# 背景（2026-09-27 清库后暴露）：有一批用例**写的时候就假定 `job_profiles` 非空**
# （作者注释原话"真库现在有 82 条，替不掉"）—— 例如问「有哪些岗位」命中 L1 工作流、
# 断言有 viz；或"viz 行数/分布之和 == 岗位总数"这类对账断言。空库时工作流**故意不发图**
# （不编数据），于是它们全红。
# 更隐蔽的是：**全量跑时它们靠 `test_admin_jobs` 泄漏的岗位"碰巧"通过**（顺序相关），
# 单独跑或清库后就红 —— 所以统一用下面的实现让它们与库状态、用例顺序无关。
# 库里本来有数据就不插手，用完只删自己造的那两条。

_ENSURE_JOBS_PREFIX = f"ensjobs_{int(time.time())}"


async def seed_jobs_if_empty() -> bool:
    """`job_profiles` 为空时造 2 条岗位；返回**是否本次造的**（有数据则 False）。"""
    from app.domain.models.job import JobProfile
    from app.domain.services.job_persist_service import upsert_job_profile

    async with test_session_factory() as session:
        total = (
            await session.execute(select(func.count()).select_from(JobProfile))
        ).scalar() or 0
        if total:
            return False
        for suffix in ("甲", "乙"):
            await upsert_job_profile(session, {"title": f"{_ENSURE_JOBS_PREFIX}_{suffix}"})
        await session.commit()
        return True


async def drop_seeded_jobs() -> None:
    """删掉 `seed_jobs_if_empty()` 造的那两条（只按自己的前缀删，不碰其他数据）。"""
    async with test_session_factory() as session:
        await session.execute(
            text("DELETE FROM job_profiles WHERE title LIKE :p"),
            {"p": f"{_ENSURE_JOBS_PREFIX}%"},
        )
        await session.commit()


@pytest.fixture
def ensure_some_jobs():
    """函数级：保证库非空（用完还原）。

    需要**类级/模块级**时，别复制这套逻辑 —— 直接在你的 fixture 里调
    `seed_jobs_if_empty()` / `drop_seeded_jobs()`（同一个实现，作用域各取所需）。
    """
    created = asyncio.run(seed_jobs_if_empty())
    yield
    if created:
        asyncio.run(drop_seeded_jobs())


# ── 「保证库里有岗位向量」的共享实现 ────────────────────────────────────────────
# 背景（2026-10-09 CI 修复）：`test_e2e_business_chain` 的匹配/报告用例前提是
# **库里有岗位向量**（"库里有 ≥3 条岗位向量就必然拿到 ≥3 条候选"）。开发库里有
# 82 条真实岗位向量，所以本地一直绿；但全新库（CI / 新克隆）里是 **0 条** ——
# 岗位向量由**导入链路**写入（`job_agent/tools/db_writer.py`），测试不跑导入，
# 于是匹配永远 0 结果、报告拿不到 3 项。这里用**确定性替身向量**补齐，
# 让链路用例不再依赖"某个库恰好被导入过"。库里本来够就完全不插手。

_ENSURE_VECTORS_PREFIX = f"ensvec_{int(time.time())}"
_EMBEDDING_DIM = 1024


async def seed_job_vectors_if_missing(minimum: int = 3) -> list[int]:
    """保证 `job_match_embeddings` 至少 `minimum` 条；返回**本次新建的岗位 id**。"""
    from app.domain.models.vector import JobMatchEmbedding
    from app.domain.services.job_persist_service import upsert_job_profile

    created: list[int] = []
    async with test_session_factory() as session:
        total = (
            await session.execute(select(func.count()).select_from(JobMatchEmbedding))
        ).scalar() or 0
        if total >= minimum:
            return created

        for index in range(minimum - total):
            profile, _ = await upsert_job_profile(
                session, {"title": f"{_ENSURE_VECTORS_PREFIX}_{index}"}
            )
            session.add(
                JobMatchEmbedding(
                    job_profile_id=profile.id,
                    content=f"seed job vector {index}",
                    embedding=[0.01] * _EMBEDDING_DIM,
                )
            )
            created.append(profile.id)
        await session.commit()
    return created


async def drop_seeded_job_vectors(profile_ids: list[int]) -> None:
    """删掉 `seed_job_vectors_if_missing()` 造的数据。

    顺序不能反：`job_match_embeddings` → `job_profiles` 的外键**没有级联**，
    先删岗位会挂在 FK 上。
    """
    if not profile_ids:
        return
    from app.domain.models.job import JobProfile
    from app.domain.models.vector import JobMatchEmbedding

    async with test_session_factory() as session:
        await session.execute(
            delete(JobMatchEmbedding).where(JobMatchEmbedding.job_profile_id.in_(profile_ids))
        )
        await session.execute(delete(JobProfile).where(JobProfile.id.in_(profile_ids)))
        await session.commit()


@pytest.fixture
def ensure_job_vectors():
    """函数级：保证库里有 ≥3 条岗位向量（用完还原；本来就有则不动）。"""
    created = asyncio.run(seed_job_vectors_if_missing())
    yield
    asyncio.run(drop_seeded_job_vectors(created))


# ── 「离线 LLM」替身 ───────────────────────────────────────────────────────────
# 背景（2026-10-09 CI 修复）：公开仓库的 CI **没有任何 LLM key**（也不该有），
# 而简历解析 / 报告生成这两条链路会直接调 LLM 网关 → 空配置时抛
# `LLMGatewayError: No LLM providers configured`，接口 500、用例全红。
# 这两条链路的**契约**（上传→解析落库、报告生成→落库/下载）与模型输出内容无关，
# 所以统一用确定性替身：零网络、零计费、可复现。
# （开发库里有真 key，所以本地一直看不出来 —— 这正是"CI 才暴露"的那类问题。）

#: 简历解析 LLM 的确定性产出（须能通过 `ParsedResume.model_validate`）
FAKE_PARSED_RESUME: dict = {
    "basic_info": {"name": "张三", "degree": "本科", "major": "计算机科学与技术"},
    "intention": {"target_position": ["后端工程师"], "target_city": ["北京"]},
    "hard_skills": {"tags": ["Java", "MySQL"], "certificates": ["CET-6"]},
    "dimension_scoring": {
        "profile_type": "candidate",
        "total_dim_score": 3.5,
        "dimensions": {
            "专业技术能力": {"score": 4.0, "sub_dimensions": {"编程": 4.0}},
            "实践经验背景": {"score": 3.0, "sub_dimensions": {"实习": 3.0}},
            "通用软素质": {"score": 3.5, "sub_dimensions": {"沟通": 3.5}},
            "职业匹配度": {"score": 3.0, "sub_dimensions": {"意向": 3.0}},
            "成长潜力": {"score": 3.5, "sub_dimensions": {"学习": 3.5}},
            "基础资质条件": {"score": 4.0, "sub_dimensions": {"学历": 4.0}},
        },
    },
}

#: 报告生成 LLM 的确定性产出（Markdown 正文）
FAKE_REPORT_TEXT = (
    "## 模块一 个人概况\n张三，本科，计算机科学与技术。\n\n"
    "## 模块二 能力优势分析\n具备扎实的编程基础。\n\n"
    "## 模块六 成长路径建议\n短期补齐工程实践，中期深入分布式系统。\n"
)


#: split 模式（C 方案）的确定性证据池：与 `FAKE_PARSED_RESUME` 配套
FAKE_SPLIT_EVIDENCE: list[dict] = [
    {
        "id": "p1",
        "type": "work",
        "title": "后端实习",
        "text": "独立开发订单模块并上线",
        "skills": ["Java"],
        "supports_dimensions": ["专业技术能力", "实践经验背景"],
        "source_layer": None,
    }
]


@pytest.fixture(scope="module")
def offline_resume_parser():
    """把简历解析的 LLM 换成确定性替身（**single + split 两条链路都覆盖**）。

    2026-11-18（C 方案 S10）起默认走 split：上传链路调用的是
    `extract_profile → score_dimensions`，不再调 `_parse_resume`。这里同时 patch
    图模块里的两个 split 节点（图在 `build_parse_graph` 里按模块全局名取节点），
    这样 API 测试依旧零网络；节点内部逻辑由 `test_graph/test_dimension_scoring` 覆盖。
    """
    from app.core.dimensions.rubrics import DIMENSION_ORDER
    from app.core.resume_agent import parse_graph as parse_graph_mod
    from app.core.resume_agent.tools import resume_parser

    fake_split_parsed = {
        key: value for key, value in FAKE_PARSED_RESUME.items() if key != "dimension_scoring"
    }
    fake_dimensions = {
        dim: {"score": 6.0, "sub_dimensions": {}, "evidence_refs": ["p1"], "status": "ok"}
        for dim in DIMENSION_ORDER
    }

    async def _fake_extract_profile(state) -> dict:
        return {
            "parsed_resume": dict(fake_split_parsed),
            "evidence_pool": [dict(item) for item in FAKE_SPLIT_EVIDENCE],
            "basic_info": dict(fake_split_parsed.get("basic_info") or {}),
            "status": "extracted",
        }

    async def _fake_score_dimensions(state) -> dict:
        return {
            "dimension_scoring": {
                "profile_type": "candidate",
                "dimensions": dict(fake_dimensions),
            },
            "scoring_meta": {"mode": "split", "dims_ok": 6},
            "warnings": [],
            "status": "scored",
        }

    with (
        patch.object(
            resume_parser, "_parse_resume", new=AsyncMock(return_value=FAKE_PARSED_RESUME)
        ),
        patch.object(parse_graph_mod, "node_extract_profile", new=_fake_extract_profile),
        patch.object(parse_graph_mod, "node_score_dimensions", new=_fake_score_dimensions),
    ):
        yield


@pytest.fixture(scope="module")
def offline_report_llm():
    """把报告生成 LLM 换成确定性替身（`report_builder` 里 `get_llm_gateway` 是模块级名字）。"""
    from app.core.resume_agent.tools import report_builder

    fake_response = SimpleNamespace(content=FAKE_REPORT_TEXT)
    fake_gateway = SimpleNamespace(ainvoke=AsyncMock(return_value=fake_response))

    with patch.object(report_builder, "get_llm_gateway", lambda: fake_gateway):
        yield


# ── 模型配置全局保险（2026-12-08）──────────────────────────────────────────────
# 测试直连 dev 库（见文件顶部 test_engine）。历史事故：用例通过管理端接口解绑
# `llm_routes`，把真实绑定删掉且没有任何报错，抽取/画像/聚合随后全部拿到骨架结果
# （详见 test_admin_llm_config.clean_llm_registry 的注释）。那次只在单个模块里加了
# 还原；这里是**会话级兜底**，保护管理端里配置的真实供应商、模型、路由：
#   会话开始 → 给三张表里当时存在的行拍快照
#   会话结束 → 逐行比对，被改/被删的按快照写回，并用 warning 列出还原了什么
# 快照只收“会话开始前就存在”的行，所以测试自己造的数据不会被当成真实数据复活；
# 已知的测试供应商前缀在此排除，防止上次中断的残留被写回。

_LLM_CONFIG_TEST_PROVIDER_PREFIXES = ("b21_", "p4tool_", "l1p_")


async def _snapshot_llm_config() -> list[tuple]:
    from sqlalchemy import MetaData, Table, select

    meta = MetaData()
    tables: dict[str, Table] = {}
    async with test_engine.connect() as conn:
        for name in ("llm_providers", "llm_models", "llm_routes"):
            tables[name] = await conn.run_sync(lambda sync, n=name: Table(n, meta, autoload_with=sync))
    async with test_session_factory() as session:
        rows = {
            name: [dict(row) for row in (await session.execute(select(table))).mappings()]
            for name, table in tables.items()
        }
    kept_providers = {
        row["id"]
        for row in rows["llm_providers"]
        if not str(row.get("name") or "").startswith(_LLM_CONFIG_TEST_PROVIDER_PREFIXES)
    }
    kept_models = {row["id"] for row in rows["llm_models"] if row.get("provider_id") in kept_providers}
    return [
        (tables["llm_providers"], "id", [row for row in rows["llm_providers"] if row["id"] in kept_providers]),
        (tables["llm_models"], "id", [row for row in rows["llm_models"] if row["id"] in kept_models]),
        (
            tables["llm_routes"],
            "function_key",
            [row for row in rows["llm_routes"] if row.get("model_id") in kept_models],
        ),
    ]


async def _restore_llm_config(snapshot: list[tuple]) -> list[str]:
    from sqlalchemy import select
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    notes: list[str] = []
    async with test_session_factory() as session:
        for table, key, rows in snapshot:
            current = {
                row[key]: dict(row)
                for row in (await session.execute(select(table))).mappings()
            }
            for row in rows:
                now = current.get(row[key])
                # 仅 id/created_at/updated_at 变化 = 行被删后重建（功能字段一致），不算改动
                changed = [
                    col
                    for col, value in row.items()
                    if now is None or (now.get(col) != value and col not in ("id", "created_at", "updated_at"))
                ]
                if now is not None and not changed:
                    continue
                await session.execute(
                    pg_insert(table)
                    .values(**row)
                    .on_conflict_do_update(index_elements=[table.c[key]], set_=row)
                )
                notes.append(
                    f"{table.name}.{key}={row[key]} "
                    + ("被删除 → 已写回" if now is None else f"被修改（{', '.join(changed)}）→ 已还原")
                )
        await session.commit()
    return notes


@pytest.fixture(scope="session", autouse=True)
def protect_llm_config():
    """会话级兜底：任何用例改动了真实模型配置，结束后按快照还原并告警。"""
    import warnings

    try:
        snapshot = asyncio.run(_snapshot_llm_config())
    except Exception as exc:  # noqa: BLE001 - 表未迁移时不能阻塞测试
        warnings.warn(f"模型配置保护未启用（读取失败）：{exc}", stacklevel=1)
        yield
        return
    yield
    try:
        notes = asyncio.run(_restore_llm_config(snapshot))
    except Exception as exc:  # noqa: BLE001 - 还原失败要让人看见，但不能盖掉用例结果
        warnings.warn(f"模型配置保护还原失败，请立即检查 llm_* 三张表：{exc}", stacklevel=1)
        return
    if notes:
        from app.core.llm.registry import clear_registry_snapshot, invalidate_llm_registry

        clear_registry_snapshot()
        invalidate_llm_registry()
        warnings.warn(
            "测试改动了真实的模型配置，已按会话开始时的快照还原：\n" + "\n".join(notes),
            stacklevel=1,
        )


# ── 测试账号清理（2026-12-09）──────────────────────────────────────────────────
# 背景：测试通过注册接口建的账号（admin_credentials / student_credentials /
# authed_user / 各文件自己的 _create_user）此前从不删除，users 表每跑一次就多几个
# （开发库一度 10 个账号里 9 个是测试遗留）。
# 做法：会话开始时记下全部用户编号，结束时把**期间新增的账号**按外键顺序删掉。
# 只删“本次会话新增”的行，会话前已存在的账号一律不动。


async def _all_user_ids() -> set[int]:
    async with test_session_factory() as session:
        return set((await session.execute(text("SELECT id FROM users"))).scalars().all())


async def _delete_users(user_ids: list[int]) -> int:
    """删账号及其名下数据。

    `chat_sessions.user_id`、`resumes.user_id`、`chat_messages.session_id` 是“有子记录
    则拒绝删除”的外键，必须先删；其余子表由数据库的级联删除处理。
    """
    if not user_ids:
        return 0
    async with test_session_factory() as session:
        for statement in (
            "DELETE FROM chat_messages WHERE session_id IN "
            "(SELECT id FROM chat_sessions WHERE user_id IN :ids)",
            "DELETE FROM chat_sessions WHERE user_id IN :ids",
            "DELETE FROM resumes WHERE user_id IN :ids",
        ):
            await session.execute(text(statement).bindparams(bindparam("ids", expanding=True)), {"ids": user_ids})
        result = await session.execute(
            text("DELETE FROM users WHERE id IN :ids").bindparams(bindparam("ids", expanding=True)), {"ids": user_ids}
        )
        await session.commit()
        return int(result.rowcount or 0)


@pytest.fixture(scope="session", autouse=True)
def remove_test_accounts():
    """会话级兜底：测试期间新注册的账号，会话结束后全部删除。"""
    import warnings

    try:
        before = asyncio.run(_all_user_ids())
    except Exception as exc:  # noqa: BLE001 - 表不可用时不能阻塞测试
        warnings.warn(f"测试账号清理未启用（读取 users 失败）：{exc}", stacklevel=1)
        yield
        return
    yield
    try:
        leftovers = sorted(asyncio.run(_all_user_ids()) - before)
        removed = asyncio.run(_delete_users(leftovers)) if leftovers else 0
    except Exception as exc:  # noqa: BLE001 - 清理失败要让人看见，但不能盖掉用例结果
        warnings.warn(f"测试账号清理失败，users 表可能遗留测试账号，请检查：{exc}", stacklevel=1)
        return
    if leftovers:
        warnings.warn(
            f"已删除 {removed} 个测试期间注册的账号（用户编号：{leftovers[:10]}{'…' if len(leftovers) > 10 else ''}）",
            stacklevel=1,
        )


# ── 浏览器采集的当日额度隔离（2026-12-09，S3）────────────────────────────────
# 背景：浏览器采集适配器默认把「今天打开了多少个岗位详情页」记在
# backend/.state/boss_browser_quota.json。单测里不指定额度对象就会读写这个真实文件，
# 跑几轮测试就把当天 300 的额度吃光（实测一次就消耗了 103）。
# 做法：所有测试统一把额度文件指到临时目录；测试结束后临时目录由 pytest 清理。


@pytest.fixture(scope="session", autouse=True)
def isolate_collect_browser_quota(tmp_path_factory):
    from app.config import get_settings
    from app.core.job_agent.collect import browser as collect_browser
    from pytest import MonkeyPatch

    state_file = str(tmp_path_factory.mktemp("collect_browser_state") / "quota.json")
    patch = MonkeyPatch()
    patch.setattr(
        collect_browser,
        "get_settings",
        lambda: get_settings().model_copy(update={"collect_browser_state_file": state_file}),
    )
    yield
    patch.undo()


# ── 风控冷却锁的隔离（2026-12-15）─────────────────────────────────────────────
# 同一类问题：适配器撞到风控会把「冷却到什么时候」写进 backend/.state/boss_risk_lock.json。
# 单测里不隔离的话，一个用例触发了风控，后面所有用例都会被"冷却中"挡掉（实测 26 个连环失败）。
# 做法：每个用例用独立的锁文件，触发风控也只污染自己的临时目录。


@pytest.fixture(autouse=True)
def isolate_collect_browser_risk_lock(tmp_path, monkeypatch):
    from app.config import get_settings
    from app.core.job_agent.collect.adapters import boss_browser as boss_browser_module

    lock_file = str(tmp_path / "boss_risk_lock.json")
    monkeypatch.setattr(
        boss_browser_module,
        "get_settings",
        lambda: get_settings().model_copy(update={"collect_browser_risk_lock_file": lock_file}),
    )
    # 顺带把"叫宿主机弹窗"也隔离掉：单测绝不能真去连 host.docker.internal:8766 或读桌面上
    # 上次留下的窗口状态。要测弹窗救援的用例自己再 monkeypatch 这两个函数。
    monkeypatch.setattr(
        boss_browser_module,
        "request_host_login",
        lambda *args, **kwargs: {
            "ok": False,
            "reason": "bridge_off",
            "hint": "测试环境没有宿主机登录桥",
        },
    )
    monkeypatch.setattr(boss_browser_module, "read_window_state", lambda: ("none", ""))
