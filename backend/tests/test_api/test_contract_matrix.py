"""S12-2 全接口契约矩阵（自动从 OpenAPI 生成，覆盖 106 条路由）。

验证维度：
- 未登录 → 401（不是 422/500）
- 学生 token 调管理端 → 403
- 路径参数类型错误 → 422（字段级定位）
- 资源不存在 → 404
- 必填请求体缺失 → 422
- 分页边界不 500
- 无效 token → 401
- 方法不允许 → 405
- 未知路径 → 404
- 关键学生端响应的契约字段
"""

from __future__ import annotations

import uuid

import pytest
from app.main import app
from fastapi.testclient import TestClient

SPEC = app.openapi()
PUBLIC_OPS = {
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/admin/auth/login"),
}
HTTP_METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH"}

OPS: list[tuple[str, str, dict]] = [
    (method.upper(), path, op)
    for path, item in SPEC["paths"].items()
    for method, op in item.items()
    if method.upper() in HTTP_METHODS and path.startswith("/api/v1")
]


def op_id(method: str, path: str) -> str:
    return f"{method} {path}"


def resolve_schema(schema: dict) -> dict:
    ref = schema.get("$ref")
    if not ref:
        return schema
    name = ref.rsplit("/", 1)[-1]
    return SPEC["components"]["schemas"].get(name, {})


def path_params(op: dict) -> list[dict]:
    return [p for p in op.get("parameters", []) if p.get("in") == "path"]


def query_params(op: dict) -> list[dict]:
    return [p for p in op.get("parameters", []) if p.get("in") == "query"]


def sample_value(param: dict, *, valid: bool = True):
    """给路径参数一个合法值；valid=False 时给类型错误值。"""
    schema = resolve_schema(param.get("schema", {}))
    kind = schema.get("type")
    fmt = schema.get("format")
    if not valid:
        return "not-a-valid-value"
    if kind == "integer":
        return 1
    if fmt == "uuid" or schema.get("format") == "uuid":
        return str(uuid.uuid4())
    return "1"


def build_url(path: str, op: dict, *, valid: bool = True) -> str:
    url = path
    for param in path_params(op):
        name = param["name"]
        url = url.replace("{" + name + "}", str(sample_value(param, valid=valid)))
    return url


def required_body_fields(op: dict) -> list[str] | None:
    """返回必填请求体字段；None 表示该路由没有请求体。"""
    body = op.get("requestBody")
    if not body:
        return None
    for content in body.get("content", {}).values():
        schema = resolve_schema(content.get("schema", {}))
        return list(schema.get("required", []) or [])
    return []


def all_ops(exclude_public: bool = False):
    for method, path, op in OPS:
        if exclude_public and (method, path) in PUBLIC_OPS:
            continue
        yield pytest.param(method, path, op, id=op_id(method, path))


@pytest.fixture(scope="module")
def anon() -> TestClient:
    """不带任何默认头的客户端（client fixture 可能被其它用例塞了 token）。"""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def student_headers(client, authed_user) -> dict[str, str]:
    token = client.headers.get("Authorization")
    assert token, "authed_user 应已把学生 token 写进 client.headers"
    return {"Authorization": token}


@pytest.fixture(scope="module")
def admin_headers(admin_token) -> dict[str, str]:
    return {"Authorization": f"Bearer {admin_token}"}


# ── 1. 未登录一律 401 ──────────────────────────────────────────────────────


@pytest.mark.parametrize("method,path,op", list(all_ops(exclude_public=True)))
def test_unauthenticated_returns_401(anon: TestClient, method: str, path: str, op: dict):
    url = build_url(path, op)
    body = {} if required_body_fields(op) is not None else None
    resp = anon.request(method, url, json=body)
    assert resp.status_code == 401, f"{method} {url} 期望 401，实际 {resp.status_code}: {resp.text[:200]}"
    detail = resp.json().get("detail")
    assert isinstance(detail, str) and detail.strip(), "401 必须带具体文案"


# ── 2. 学生 token 调管理端 → 403 ────────────────────────────────────────────


ADMIN_OPS = [(m, p, o) for m, p, o in OPS if p.startswith("/api/v1/admin/") and (m, p) not in PUBLIC_OPS]


@pytest.mark.parametrize("method,path,op", [pytest.param(m, p, o, id=op_id(m, p)) for m, p, o in ADMIN_OPS])
def test_student_token_on_admin_returns_403(client, student_headers, method: str, path: str, op: dict):
    url = build_url(path, op)
    body = {} if required_body_fields(op) is not None else None
    resp = client.request(method, url, json=body, headers=student_headers)
    assert resp.status_code == 403, f"{method} {url} 期望 403，实际 {resp.status_code}: {resp.text[:200]}"
    assert "Admin" in str(resp.json().get("detail"))


# ── 3. 路径参数类型错误 → 422 ────────────────────────────────────────────────


TYPED_PARAM_OPS = []
for _m, _p, _o in OPS:
    if (_m, _p) in PUBLIC_OPS:
        continue
    typed = [
        param for param in path_params(_o)
        if resolve_schema(param.get("schema", {})).get("type") in {"integer", "number"}
        or resolve_schema(param.get("schema", {})).get("format") == "uuid"
    ]
    if typed:
        TYPED_PARAM_OPS.append((_m, _p, _o))


@pytest.mark.parametrize(
    "method,path,op",
    [pytest.param(m, p, o, id=op_id(m, p)) for m, p, o in TYPED_PARAM_OPS],
)
def test_invalid_path_param_returns_422(client, student_headers, admin_headers, method: str, path: str, op: dict):
    headers = admin_headers if path.startswith("/api/v1/admin/") else student_headers
    url = build_url(path, op, valid=False)
    body = {} if required_body_fields(op) is not None else None
    resp = client.request(method, url, json=body, headers=headers)
    assert resp.status_code == 422, f"{method} {url} 期望 422，实际 {resp.status_code}: {resp.text[:200]}"
    detail = resp.json().get("detail")
    assert isinstance(detail, list) and detail, "422 必须返回字段级 detail"


# ── 4. 资源不存在 → 404 ─────────────────────────────────────────────────────


def _unknown_url(op: dict) -> str:
    # 让所有路径参数都指向"合法但不存在"的值
    for param in path_params(op):
        schema = resolve_schema(param.get("schema", {}))
        if schema.get("type") == "integer":
            return str(999999999)
        if schema.get("format") == "uuid":
            return str(uuid.uuid4())
    return "unknown-ref"


GETLIKE_ID_OPS = [
    (m, p, o)
    for m, p, o in OPS
    if m in {"GET", "DELETE"}
    and len(path_params(o)) == 1
    and (m, p) not in PUBLIC_OPS
    # /users/{id} 对非本人返回 403（有意不暴露资源是否存在），单独断言
    and not p.startswith("/api/v1/users/")
]


@pytest.mark.parametrize(
    "method,path,op",
    [pytest.param(m, p, o, id=op_id(m, p)) for m, p, o in GETLIKE_ID_OPS],
)
def test_unknown_resource_returns_404(client, student_headers, admin_headers, method: str, path: str, op: dict):
    headers = admin_headers if path.startswith("/api/v1/admin/") else student_headers
    param = path_params(op)[0]
    url = path.replace("{" + param["name"] + "}", _unknown_url(op))
    resp = client.request(method, url, headers=headers)
    assert resp.status_code == 404, f"{method} {url} 期望 404，实际 {resp.status_code}: {resp.text[:200]}"
    assert resp.json().get("detail"), "404 必须带具体文案"


# ── 5. 必填请求体缺失 → 422 ──────────────────────────────────────────────────


BODY_OPS = []
for _m, _p, _o in OPS:
    _required = required_body_fields(_o)
    if _required:
        BODY_OPS.append((_m, _p, _o))


@pytest.mark.parametrize(
    "method,path,op",
    [pytest.param(m, p, o, id=op_id(m, p)) for m, p, o in BODY_OPS],
)
def test_missing_required_body_returns_422(client, student_headers, admin_headers, method: str, path: str, op: dict):
    headers = admin_headers if path.startswith("/api/v1/admin/") else student_headers
    url = build_url(path, op)
    resp = client.request(method, url, json={}, headers=headers)
    assert resp.status_code == 422, f"{method} {url} 期望 422，实际 {resp.status_code}: {resp.text[:200]}"
    detail = resp.json().get("detail")
    assert isinstance(detail, list) and detail
    assert any("body" in str(item.get("loc")) for item in detail), f"422 应定位到 body: {detail}"


# ── 6. 分页边界：不 500，越界参数被拒或明确截断 ─────────────────────────────


PAGED_OPS = [
    (m, p, o)
    for m, p, o in OPS
    if m == "GET" and any(q.get("name") in {"limit", "page_size"} for q in query_params(o))
]
PAGE_CASES = []
for _m, _p, _o in PAGED_OPS:
    for _q in query_params(_o):
        if _q.get("name") not in {"limit", "page_size", "skip", "page"}:
            continue
        for _v in (-1, 0, 100000):
            PAGE_CASES.append((_m, _p, _o, _q["name"], _v))


def _paged_headers(path: str, student_headers: dict, admin_headers: dict) -> dict:
    # /api/v1/users 列表是管理员接口（F1），其余学生接口用学生 token
    return admin_headers if path.startswith("/api/v1/admin/") or path == "/api/v1/users" else student_headers


@pytest.mark.parametrize(
    "method,path,op,param,value",
    [pytest.param(m, p, o, name, v, id=f"{op_id(m, p)}?{name}={v}") for m, p, o, name, v in PAGE_CASES],
)
def test_pagination_boundary_no_500(
    client, student_headers, admin_headers, method: str, path: str, op: dict, param: str, value: int
):
    headers = _paged_headers(path, student_headers, admin_headers)
    resp = client.request(method, build_url(path, op) + f"?{param}={value}", headers=headers)
    assert resp.status_code != 500, f"{op_id(method, path)}?{param}={value} 返回 500"
    assert resp.status_code in {200, 422}, (
        f"{op_id(method, path)}?{param}={value} 返回 {resp.status_code}，应为 200（截断）或 422（拒绝）"
    )


# ── 7. 无效 / 过期 token → 401 ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "header",
    ["Bearer not-a-token", "Basic abc", "Bearer "],
    ids=["garbage", "wrong-scheme", "empty-token"],
)
def test_invalid_token_returns_401(anon: TestClient, header: str):
    resp = anon.get("/api/v1/profile", headers={"Authorization": header})
    assert resp.status_code == 401
    assert resp.json().get("detail")


# ── 8. 方法不允许 → 405；未知路径 → 404 ────────────────────────────────────


def test_method_not_allowed_405(client, student_headers):
    resp = client.patch("/api/v1/jobs", headers=student_headers)
    assert resp.status_code == 405


def test_unknown_path_404(anon: TestClient):
    resp = anon.get("/api/v1/definitely-not-a-route")
    assert resp.status_code == 404


# ── 9. 学生端关键响应契约 ──────────────────────────────────────────────────


def test_me_contract(client, student_headers):
    resp = client.get("/api/v1/auth/me", headers=student_headers)
    assert resp.status_code == 200
    body = resp.json()
    for key in ("id", "username", "role"):
        assert key in body, f"/auth/me 缺少字段 {key}"
    assert "password" not in body and "hashed_password" not in body


def test_jobs_list_contract(client, student_headers):
    resp = client.get("/api/v1/jobs?limit=2", headers=student_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) >= {"items", "total"}
    assert isinstance(body["items"], list) and len(body["items"]) <= 2


def test_profile_contract(client, student_headers):
    resp = client.get("/api/v1/profile", headers=student_headers)
    assert resp.status_code in {200, 404}
    if resp.status_code == 200:
        body = resp.json()
        assert "resume_form" in body, f"/profile 缺少 resume_form: {list(body)}"


def test_user_detail_denies_other_user_with_403(client, student_headers):
    """越权读他人 /users/{id}：返回 403（不暴露是否存在），不是 200/500。"""
    resp = client.get("/api/v1/users/999999999", headers=student_headers)
    assert resp.status_code == 403
    assert resp.json().get("detail")


def test_reports_records_contract(client, student_headers):
    resp = client.get("/api/v1/reports/records", headers=student_headers)
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


def test_trailing_slash_list_route(client, admin_headers):
    """F2：空路径列表路由带尾斜杠时应 200 或 307，不能 404/500。"""
    resp = client.get("/api/v1/admin/jobs/", headers=admin_headers, follow_redirects=False)
    assert resp.status_code in {200, 307}
