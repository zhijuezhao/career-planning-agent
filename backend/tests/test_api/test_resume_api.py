import time

import pytest
from app.main import app
from fastapi.testclient import TestClient

# 同 test_resume.py：CI 无 LLM key，解析链路用 conftest 的离线替身。
pytestmark = pytest.mark.usefixtures("offline_resume_parser", "offline_report_llm")

_ts = str(int(time.time()))


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.fixture(scope="module")
def auth_token(client: TestClient) -> str:
    uname = f"t12_2_user_{_ts}"
    client.post("/api/v1/auth/register", json={
        "username": uname,
        "password": "testpass123456",
    })
    resp = client.post("/api/v1/auth/login", json={
        "username": uname,
        "password": "testpass123456",
    })
    return resp.json()["access_token"]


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
def uploaded_resume_id(client: TestClient, auth_token: str) -> int:
    resp = client.post(
        "/api/v1/resume/upload",
        files={"file": ("test.pdf", MINIMAL_PDF, "application/pdf")},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "parsed"
    return resp.json()["resume_id"]


def test_same_pdf_uploaded_twice_returns_already_parsed(
    client: TestClient, auth_token: str, uploaded_resume_id: int
):
    """同一份已解析 PDF 再上传：默认返回 409 提示已有，不新建记录也不重复烧 LLM。

    前端拿到 `RESUME_ALREADY_PARSED` 后弹窗提示已有，由用户选择「新增一条」或「覆盖已有」。
    """
    resp = client.post(
        "/api/v1/resume/upload",
        files={"file": ("again.pdf", MINIMAL_PDF, "application/pdf")},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "RESUME_ALREADY_PARSED"
    assert detail["resume_id"] == uploaded_resume_id
    assert "已经解析过" in detail["message"]


def test_get_latest_resume(client: TestClient, auth_token: str, uploaded_resume_id: int):
    resp = client.get(
        "/api/v1/resume/latest",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["resume_id"] == uploaded_resume_id
    assert "status" in data
    assert "created_at" in data


def test_get_resume_detail(client: TestClient, auth_token: str, uploaded_resume_id: int):
    resp = client.get(
        f"/api/v1/resume/{uploaded_resume_id}",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["resume_id"] == uploaded_resume_id
    assert data["file_name"] == "test.pdf"
    assert "parsed_data" in data


def test_force_upload_creates_new_resume_record(
    client: TestClient, auth_token: str, uploaded_resume_id: int
):
    """用户确认重新上传后：新增一条 Resume 记录，旧记录保留，不覆盖。"""
    resp = client.post(
        "/api/v1/resume/upload",
        files={"file": ("again.pdf", MINIMAL_PDF, "application/pdf")},
        data={"force": "true"},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["resume_id"] != uploaded_resume_id, "强制重传必须新增记录"
    assert body["status"] == "parsed"
    assert body["five_layers"] is not None

    # 旧记录仍在且可读；最新简历变成新记录
    old = client.get(
        f"/api/v1/resume/{uploaded_resume_id}",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert old.status_code == 200
    latest = client.get(
        "/api/v1/resume/latest",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert latest.status_code == 200
    assert latest.json()["resume_id"] == body["resume_id"]

    # 未带 force 再传同一份：仍然提示已有，并指向最新那条记录
    again = client.post(
        "/api/v1/resume/upload",
        files={"file": ("again3.pdf", MINIMAL_PDF, "application/pdf")},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert again.status_code == 409
    assert again.json()["detail"]["resume_id"] == body["resume_id"]


def test_overwrite_upload_updates_existing_record_in_place(
    client: TestClient, auth_token: str, uploaded_resume_id: int
):
    """用户选择「覆盖已有」：复用原 resume_id 原地替换文件与解析结果，不新增记录。"""
    latest_before = client.get(
        "/api/v1/resume/latest",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert latest_before.status_code == 200
    target_id = latest_before.json()["resume_id"]
    assert target_id != uploaded_resume_id  # 上一测试 force 新增的那条

    resp = client.post(
        "/api/v1/resume/upload",
        files={"file": ("overwritten.pdf", MINIMAL_PDF, "application/pdf")},
        data={"overwrite": "true"},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["resume_id"] == target_id, "覆盖必须复用原记录 ID"
    assert body["status"] == "parsed"
    assert body["five_layers"] is not None

    detail = client.get(
        f"/api/v1/resume/{target_id}",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert detail.status_code == 200
    assert detail.json()["file_name"] == "overwritten.pdf"

    latest = client.get(
        "/api/v1/resume/latest",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert latest.status_code == 200
    assert latest.json()["resume_id"] == target_id

    # 旧记录（uploaded_resume_id）未被覆盖影响，仍然可读
    old = client.get(
        f"/api/v1/resume/{uploaded_resume_id}",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert old.status_code == 200
    assert old.json()["file_name"] == "test.pdf"


def test_overwrite_parse_failure_keeps_existing_record(
    client: TestClient, auth_token: str, monkeypatch
):
    """覆盖解析失败（LLM 挂了）：原有记录字段保持不变，不能把旧画像标成 failed。"""
    latest = client.get(
        "/api/v1/resume/latest",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    target_id = latest.json()["resume_id"]
    before = client.get(
        f"/api/v1/resume/{target_id}",
        headers={"Authorization": f"Bearer {auth_token}"},
    ).json()

    async def _boom(*args, **kwargs):
        raise RuntimeError("llm down")

    monkeypatch.setattr("app.api.v1.resume.parse_resume_only", _boom)
    resp = client.post(
        "/api/v1/resume/upload",
        files={"file": ("failed-overwrite.pdf", MINIMAL_PDF, "application/pdf")},
        data={"overwrite": "true"},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 502
    assert resp.json()["detail"]["code"] == "RESUME_PARSE_FAILED"

    after = client.get(
        f"/api/v1/resume/{target_id}",
        headers={"Authorization": f"Bearer {auth_token}"},
    ).json()
    assert after["resume_id"] == target_id
    assert after["file_name"] == before["file_name"]
    assert after["status"] == before["status"] == "parsed"
    assert after["parsed_data"] == before["parsed_data"]


def test_force_and_overwrite_together_rejected(client: TestClient, auth_token: str):
    resp = client.post(
        "/api/v1/resume/upload",
        files={"file": ("conflict.pdf", MINIMAL_PDF, "application/pdf")},
        data={"force": "true", "overwrite": "true"},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "RESUME_INVALID_OPTION"


def test_get_resume_not_found(client: TestClient, auth_token: str):
    resp = client.get(
        "/api/v1/resume/999999",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 404


def test_get_report_no_profile(client: TestClient, auth_token: str, uploaded_resume_id: int):
    resp = client.get(
        f"/api/v1/resume/{uploaded_resume_id}/radar",
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert resp.status_code == 200


def test_latest_unauthorized(client: TestClient):
    resp = client.get("/api/v1/resume/latest")
    # S12：未登录统一 401（此前误返 422）
    assert resp.status_code == 401


def test_detail_unauthorized(client: TestClient):
    resp = client.get("/api/v1/resume/1")
    # S12：未登录统一 401（此前误返 422）
    assert resp.status_code == 401
