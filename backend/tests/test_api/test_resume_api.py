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

    前端拿到 `RESUME_ALREADY_PARSED` 后弹窗提示已有，由用户选择「重新上传并新增」。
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
