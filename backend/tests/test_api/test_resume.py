import asyncio
import time

import pytest
from app.main import app
from fastapi.testclient import TestClient

# 本模块要走「上传 → 解析落库」链路，而 CI 没有任何 LLM key：
# 用 conftest 的确定性替身（零网络、零计费）替换解析 LLM，见 offline_resume_parser 注释。
pytestmark = pytest.mark.usefixtures("offline_resume_parser")

_ts = str(int(time.time()))

MINIMAL_PDF = b"""\
%PDF-1.0
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R/Contents 4 0 R\
/Resources<</Font<</F1 5 0 R>>>>>>endobj
4 0 obj<</Length 44>>
stream
BT /F1 12 Tf 100 700 Td (Hello Resume) Tj ET
endstream
endobj
5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj
xref
0 6
0000000000 65535 f
0000000009 00000 n
0000000058 00000 n
0000000115 00000 n
0000000266 00000 n
0000000360 00000 n
trailer<</Size 6/Root 1 0 R>>
startxref
434
%%EOF"""


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.fixture(scope="module")
def auth_token(client: TestClient) -> str:
    uname = f"resume_user_{_ts}"
    client.post("/api/v1/auth/register", json={
        "username": uname,
        "password": "testpass123456",
    })
    resp = client.post("/api/v1/auth/login", json={
        "username": uname,
        "password": "testpass123456",
    })
    return resp.json()["access_token"]


def test_upload_pdf_success(client: TestClient, auth_token: str):
    resp = client.post(
        "/api/v1/resume/upload",
        files={"file": ("resume.pdf", MINIMAL_PDF, "application/pdf")},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "resume_id" in data
    assert data["status"] == "parsed"
    assert data["warning"] is None

    detail = client.get(
        f"/api/v1/resume/{data['resume_id']}",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert detail.status_code == 200
    assert detail.json()["page_count"] == 1


def test_upload_persists_raw_text_for_audit(client: TestClient, auth_token: str):
    """审计 H：抽到的原文要落库 —— 否则"当时到底抽到了什么"无从复盘。"""
    resp = client.post(
        "/api/v1/resume/upload",
        files={"file": ("resume.pdf", MINIMAL_PDF, "application/pdf")},
        data={"force": "true"},  # 上一测试已传过同文件，这里强制新增一条验证 raw_text 落库
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 200
    resume_id = resp.json()["resume_id"]

    async def _read() -> tuple[str | None, int | None]:
        from app.domain.models.resume import Resume
        from app.infrastructure.database import async_session_factory

        async with async_session_factory() as session:
            row = await session.get(Resume, resume_id)
            return row.raw_text, row.page_count

    raw_text, page_count = asyncio.run(_read())
    assert raw_text and "Hello Resume" in raw_text
    assert page_count == 1


def test_upload_skips_second_text_extraction(client: TestClient, auth_token: str):
    """审计 D：文本已在接口层抽过 → 图里的抽取节点必须跳过。

    做法：把**模块里的** `_extract_pdf_text` 换成"一被调用就炸"的替身。
    接口层用的是导入时绑定的函数对象（不受影响），只有 `node_extract_pdf` 会拿到
    打了补丁的那个 —— 上传仍然成功就证明图没有再次同步跑 pdfplumber。
    """
    from unittest.mock import patch

    with patch(
        "app.core.resume_agent.tools.pdf_text_extractor._extract_pdf_text",
        side_effect=AssertionError("图里不该再抽一次文本"),
    ), patch(
        # 换个 hash，避开"同文件复用已解析结果"的分支，保证真的走一遍解析
        "app.api.v1.resume.compute_file_hash",
        return_value="skip_extract_" + str(int(time.time())),
    ):
        resp = client.post(
            "/api/v1/resume/upload",
            files={"file": ("resume.pdf", MINIMAL_PDF, "application/pdf")},
            headers={"Authorization": f"Bearer {auth_token}"},
        )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "parsed"


def test_upload_non_pdf_rejected(client: TestClient, auth_token: str):
    resp = client.post(
        "/api/v1/resume/upload",
        files={"file": ("readme.txt", b"not a pdf", "text/plain")},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    # 2026-10-26 审计 E：错误体改为结构化 `{code, message}`，前端按 code 给文案
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "RESUME_INVALID_FILE"
    assert "PDF" in resp.json()["detail"]["message"]


def test_upload_invalid_pdf_magic(client: TestClient, auth_token: str):
    fake_pdf = b"NOT_A_PDF_FILE_CONTENT_HERE"
    resp = client.post(
        "/api/v1/resume/upload",
        files={"file": ("fake.pdf", fake_pdf, "application/pdf")},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "RESUME_INVALID_FILE"


def test_upload_unauthorized(client: TestClient):
    resp = client.post(
        "/api/v1/resume/upload",
        files={"file": ("resume.pdf", MINIMAL_PDF, "application/pdf")},
    )
    # S12：未登录统一 401（此前误返 422）
    assert resp.status_code == 401


# ── 审计 F / I：超时上限与上传限流 ───────────────────────────────────────────


def _new_user(client: TestClient, prefix: str) -> tuple[int, dict[str, str]]:
    uname = f"{prefix}_{int(time.time() * 1000)}"
    reg = client.post(
        "/api/v1/auth/register", json={"username": uname, "password": "testpass123456"}
    )
    assert reg.status_code == 201, reg.text
    token = client.post(
        "/api/v1/auth/login", json={"username": uname, "password": "testpass123456"}
    ).json()["access_token"]
    return reg.json()["id"], {"Authorization": f"Bearer {token}"}


def test_upload_rate_limited(client: TestClient, monkeypatch):
    """审计 I：每用户每窗口 N 次；超了 429 `RESUME_RATE_LIMITED` + Retry-After。"""
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "resume_upload_rate_limit", 2)
    monkeypatch.setattr(get_settings(), "resume_upload_rate_window_seconds", 60.0)
    _, headers = _new_user(client, "ratelimit")

    for _ in range(2):
        r = client.post(
            "/api/v1/resume/upload",
            files={"file": ("resume.pdf", MINIMAL_PDF, "application/pdf")},
            data={"force": "true"},  # 限流先于同文件查重：强制新增保证前两次都返回 200
            headers=headers,
        )
        assert r.status_code == 200, r.text

    r = client.post(
        "/api/v1/resume/upload",
        files={"file": ("resume.pdf", MINIMAL_PDF, "application/pdf")},
        headers=headers,
    )
    assert r.status_code == 429
    assert r.json()["detail"]["code"] == "RESUME_RATE_LIMITED"
    assert "Retry-After" in r.headers


def test_extract_timeout_returns_504(client: TestClient, monkeypatch):
    """审计 F：抽文本超时 → 504 `RESUME_PARSE_TIMEOUT`（不把请求拖到反代超时）。"""
    from unittest.mock import patch

    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "resume_extract_timeout_seconds", 0.05)
    _, headers = _new_user(client, "extracttimeout")

    def _slow_extract(*args, **kwargs):
        time.sleep(0.5)
        return {"raw_text": "x", "page_count": 1, "truncated": False}

    with patch("app.api.v1.resume._extract_pdf_text", new=_slow_extract):
        r = client.post(
            "/api/v1/resume/upload",
            files={"file": ("slow.pdf", MINIMAL_PDF, "application/pdf")},
            headers=headers,
        )
    assert r.status_code == 504
    assert r.json()["detail"]["code"] == "RESUME_PARSE_TIMEOUT"


def test_parse_timeout_marks_resume_failed(client: TestClient, monkeypatch):
    """审计 F：LLM 超时 → 504，且 `resumes.status` 如实落成 failed（不能假装还在跑）。"""
    from unittest.mock import patch

    from app.config import get_settings
    from app.domain.models.resume import Resume
    from sqlalchemy import desc, select

    monkeypatch.setattr(get_settings(), "resume_parse_timeout_seconds", 0.05)
    _, headers = _new_user(client, "parsetimeout")

    async def _slow_parse(*args, **kwargs):
        await asyncio.sleep(0.5)
        return {}

    with patch("app.api.v1.resume.parse_resume_only", new=_slow_parse):
        r = client.post(
            "/api/v1/resume/upload",
            files={"file": ("slow_parse.pdf", MINIMAL_PDF, "application/pdf")},
            headers=headers,
        )

    assert r.status_code == 504
    assert r.json()["detail"]["code"] == "RESUME_PARSE_TIMEOUT"

    async def _read() -> tuple[str | None, str | None]:
        from app.infrastructure.database import async_session_factory

        async with async_session_factory() as session:
            row = (
                await session.execute(
                    select(Resume)
                    .where(Resume.file_name == "slow_parse.pdf")
                    .order_by(desc(Resume.id))
                    .limit(1)
                )
            ).scalar_one_or_none()
            return (row.status, row.error_message) if row else (None, None)

    status, message = asyncio.run(_read())
    assert status == "failed"
    assert "超时" in (message or "")


# ── P52：并发重复解析互斥（advisory lock）──────────────────────────────────────


def test_concurrent_same_file_returns_409(client: TestClient):
    """P52：同一份文件正在解析 → 第二个请求 409，不重复调 LLM。"""
    from unittest.mock import AsyncMock, patch

    _, headers = _new_user(client, "concurrent")

    with patch(
        "app.api.v1.resume.try_acquire_parse_lock",
        new=AsyncMock(return_value=None),
    ), patch("app.api.v1.resume.parse_resume_only", new=AsyncMock()) as parse_mock:
        resp = client.post(
            "/api/v1/resume/upload",
            files={"file": ("resume.pdf", MINIMAL_PDF, "application/pdf")},
            headers=headers,
        )

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "RESUME_PARSE_IN_PROGRESS"
    assert "正在解析中" in detail["message"]
    assert resp.headers.get("Retry-After") == "60"
    # 关键：被挡住时**一次 LLM 都不能发**
    parse_mock.assert_not_awaited()


def test_lock_released_after_failed_parse(client: TestClient):
    """解析失败也必须释放锁；否则同一份文件会永远 409（锁泄漏到连接池）。"""
    from unittest.mock import AsyncMock, patch

    from app.utils.advisory_lock import release_parse_lock, try_acquire_parse_lock
    from app.utils.file_storage import compute_file_hash

    user_id, headers = _new_user(client, "lockrelease")

    with patch(
        "app.api.v1.resume.parse_resume_only",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        resp = client.post(
            "/api/v1/resume/upload",
            files={"file": ("resume.pdf", MINIMAL_PDF, "application/pdf")},
            headers=headers,
        )
    assert resp.status_code == 502

    content_hash = compute_file_hash(MINIMAL_PDF)

    async def _lock_is_free() -> bool:
        connection = await try_acquire_parse_lock(user_id, content_hash)
        if connection is None:
            return False
        await release_parse_lock(connection, user_id, content_hash)
        return True

    assert asyncio.run(_lock_is_free()) is True
