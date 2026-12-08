"""API 安全靶场：一键建库 + 攻击探针（2026-11-22）

用途
----
对自己本地的实例做"外部攻击者视角"的接口安全自测：认证绕过、水平/垂直越权、
输入健壮性、上传面、信息泄露、账号滥用。

安全边界（重要）
----------------
* `setup` 只会操作名字里带 ``_range`` 的数据库（默认 ``career_planning_range``），
  会 **DROP + CREATE** 该库；其它库名一律拒绝，防止误伤生产数据。
* `probe` 只发 HTTP 请求，不写目标库以外的任何东西；注册的测试账号都带随机后缀。
* 探针 **不会** 调用 LLM：上传用例全部在"进入 LLM 之前"被拦截（非法/超大/空文件），
  因此不产生 token 消耗。

用法
----
    # 1) 建独立靶场库（需要能连到 Postgres）
    python backend/scripts/security/attack_range.py setup --dsn "postgresql://postgres:postgres@127.0.0.1:5432"

    # 2) 另开终端起实例（注意 DATABASE_URL 指向靶场库）
    cd backend
    $env:DATABASE_URL="postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/career_planning_range"
    $env:APP_ENV="development"
    python -m uvicorn app.main:app --port 18000

    # 3) 跑攻击
    python backend/scripts/security/attack_range.py probe --base http://127.0.0.1:18000

输出
----
每行 ``CASE|<分组>|<名称>|status=<码>|<判定>|<证据>``，末尾 ``SUMMARY`` +
``FLAG|`` 汇总需要人工看的问题项。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import re
import secrets
import string
import sys
import time

import httpx

# Windows 控制台默认 GBK，报告里的 ✓/✖/⚠️ 会直接 UnicodeEncodeError（2026-11-22 实测）。
# 脚本输出统一 UTF-8，保证 "复跑方式" 在 Windows 上真的可复现。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure") and (_stream.encoding or "").lower() not in {"utf-8", "utf8"}:
        _stream.reconfigure(encoding="utf-8")

RANGE_DB_SUFFIX = "_range"
CASE_LINES: list[str] = []


# ────────────────────────────── 工具 ──────────────────────────────


def _rec(group: str, name: str, status, verdict: str, detail: str = "") -> None:
    line = f"CASE|{group}|{name}|status={status}|{verdict}|{detail}".replace("\n", " ")
    CASE_LINES.append(line)
    print(line, flush=True)


def _rnd(n: int = 6) -> str:
    return "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(n))


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _forge(payload: dict, key: str, alg: str = "HS256", tamper: bool = False) -> str:
    header = _b64(json.dumps({"alg": alg, "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    if alg == "none":
        return f"{header}.{body}."
    sig = _b64(hmac.new(key.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest())
    if tamper:
        sig = ("A" if sig[0] != "A" else "B") + sig[1:]
    return f"{header}.{body}.{sig}"


LEAK_PATTERNS = {
    "api_key": r"sk-[A-Za-z0-9]{10,}",
    "secret_field": r'"(api_key|apikey|secret_key|jwt_secret)"\s*[:=]',
    "password_field": r'"(password|password_hash)"\s*[:=]',
    "dsn": r"postgresql(?:ql)?[+a-z]*://[^\"\s]+",
    "traceback": r"Traceback \(most recent call last\)",
    "abs_path": r'File "[A-Za-z]:\\\\?',
    "sql": r"(SELECT |INSERT INTO |UPDATE .* SET )",
}


def _leaks(text: str) -> list[str]:
    return [name for name, pat in LEAK_PATTERNS.items() if re.search(pat, text, re.IGNORECASE)]


# ────────────────────────────── setup ──────────────────────────────


def _parse_dsn(raw: str) -> dict:
    """只接受 postgresql://user:pass@host:port 形式（不含库名）。"""
    m = re.match(r"postgres(?:ql)?(?:\+asyncpg)?://([^:]+):([^@]*)@([^:/]+):(\d+)", raw)
    if not m:
        raise SystemExit("DSN 形如 postgresql://user:password@host:port")
    return dict(user=m.group(1), password=m.group(2), host=m.group(3), port=int(m.group(4)))


def _assert_range_db(name: str) -> None:
    if not name.endswith(RANGE_DB_SUFFIX):
        raise SystemExit(
            f"拒绝操作数据库 {name!r}：靶场只允许库名以 {RANGE_DB_SUFFIX!r} 结尾，防止误删真实库。"
        )


async def _setup(db_name: str, dsn: dict) -> None:
    import asyncpg

    _assert_range_db(db_name)
    conn = await asyncpg.connect(database="postgres", **dsn)
    exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname=$1", db_name)
    if exists:
        print(f"[setup] 已存在，先 DROP {db_name}")
        await conn.execute(f'DROP DATABASE "{db_name}"')
    await conn.execute(f'CREATE DATABASE "{db_name}"')
    await conn.close()
    print(f"[setup] 已创建 {db_name}")
    print("[setup] 下一步：在 backend/ 目录下用下面的环境变量起实例")
    print(f'        DATABASE_URL=postgresql+asyncpg://{dsn["user"]}:{dsn["password"]}'
          f'@{dsn["host"]}:{dsn["port"]}/{db_name}')
    print("        APP_ENV=development")
    print("        python -m uvicorn app.main:app --port 18000")
    print("[setup] 注意：还要先跑 alembic upgrade head 到该库（见报告 §1）")


# ────────────────────────────── probe ──────────────────────────────


class Range:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.api = self.base + "/api/v1"
        self.c = httpx.Client(timeout=60, follow_redirects=False)

    # —— 注册/登录（用于播种测试账号）
    def register(self, tag: str, extra: dict | None = None):
        username = f"sec_{tag}_{_rnd()}"
        body = {"username": username, "password": "Passw0rd!Sec", "email": f"{username}@example.com"}
        body.update(extra or {})
        r = self.c.post(f"{self.api}/auth/register", json=body)
        if r.status_code != 201:
            raise SystemExit(f"注册失败 {r.status_code}: {r.text[:200]}")
        token = self.c.post(
            f"{self.api}/auth/login", json={"username": username, "password": "Passw0rd!Sec"}
        ).json()["access_token"]
        return {"username": username, "id": r.json()["id"], "token": token, "resp": r.json()}


#: 生产态 `/openapi.json` 关闭后的静态兜底清单（F2）。
#: 不追求全量，只收核心路由；输出会标 MODE|routing=static 提醒覆盖率下降。
STATIC_PATHS: list[tuple[str, str]] = [
    ("GET", "/health"),
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/login"),
    ("GET", "/api/v1/auth/me"),
    ("GET", "/api/v1/jobs/facets"),
    ("GET", "/api/v1/jobs"),
    ("GET", "/api/v1/jobs/{job_id}"),
    ("GET", "/api/v1/journey/status"),
    ("POST", "/api/v1/matching/run"),
    ("GET", "/api/v1/matching/snapshots/{snapshot_id}/records"),
    ("GET", "/api/v1/profile"),
    ("PUT", "/api/v1/profile"),
    ("POST", "/api/v1/profile/snapshot"),
    ("GET", "/api/v1/profile/snapshot/{task_id}"),
    ("GET", "/api/v1/profile/snapshots"),
    ("GET", "/api/v1/profile/snapshots/{sid}"),
    ("POST", "/api/v1/reports/generate"),
    ("GET", "/api/v1/reports/records"),
    ("GET", "/api/v1/reports/records/{rid}"),
    ("GET", "/api/v1/reports/records/{rid}/download"),
    ("POST", "/api/v1/resume/upload"),
    ("GET", "/api/v1/resume/latest"),
    ("GET", "/api/v1/resume/{resume_id}"),
    ("GET", "/api/v1/resume/{resume_id}/radar"),
    ("GET", "/api/v1/resume/{resume_id}/portrait-gaps"),
    ("POST", "/api/v1/resume/{resume_id}/supplement"),
    ("GET", "/api/v1/users/{user_id}"),
    ("PUT", "/api/v1/users/{user_id}"),
    ("DELETE", "/api/v1/users/{user_id}"),
    ("POST", "/api/v1/admin/auth/login"),
    ("GET", "/api/v1/admin/users"),
    ("GET", "/api/v1/admin/reports"),
    ("GET", "/api/v1/admin/dashboard/overview"),
    ("GET", "/api/v1/admin/system/providers"),
    ("GET", "/api/v1/admin/system/models"),
    ("GET", "/api/v1/admin/raw-data"),
    ("GET", "/api/v1/admin/jobs"),
    ("GET", "/api/v1/admin/companies"),
    ("GET", "/api/v1/admin/matching/weights"),
    ("GET", "/api/v1/admin/matching/snapshots"),
    ("GET", "/api/v1/admin/import"),
    ("GET", "/api/v1/admin/chat/sessions"),
    ("GET", "/api/v1/admin/chat/messages"),
]


def _paths(base: str, client: httpx.Client) -> tuple[list[tuple[str, str]], str]:
    """返回 (路由清单, 来源模式)；`/openapi.json` 不可用（生产已关）→ 静态清单兜底。"""
    spec = client.get(f"{base}/openapi.json", timeout=30)
    if spec.status_code == 200:
        try:
            out = []
            for path, ops in spec.json()["paths"].items():
                for m in ops:
                    if m.lower() in ("get", "post", "put", "delete", "patch"):
                        out.append((m.upper(), path))
            if out:
                return out, "openapi"
        except (ValueError, KeyError):
            pass
    return list(STATIC_PATHS), "static"


def _fill(path: str) -> str:
    for name in ("resume_id", "user_id", "rid", "sid", "snapshot_id", "job_id", "record_id",
                 "weight_id", "model_id", "provider_id", "company_id", "data_id", "report_id"):
        path = path.replace("{" + name + "}", "1")
    for name in ("task_id", "message_id", "session_id", "function_key"):
        path = path.replace("{" + name + "}", "x")
    return path


def probe(rng: Range) -> None:
    a = rng.register("a")
    b = rng.register("b")
    # 自锁死用例的账号提前注册：注册限流是 IP 维度的（5 次/小时），
    # 放到 H 段之后再注册会被 429 打断（2026-11-22 实测）。
    victim = rng.register("lock")
    print(f"SEED|A={a['id']} B={b['id']}")

    # ── A. 未认证全路由
    paths, routing_mode = _paths(rng.base, rng.c)
    print(f"MODE|routing={routing_mode}|cases={len(paths)}")
    for method, path in paths:
        if path in {"/api/v1/auth/register", "/api/v1/auth/login", "/api/v1/admin/auth/login", "/health"}:
            continue
        try:
            r = rng.c.request(method, rng.base + _fill(path), json={} if method in ("POST", "PUT") else None)
        except Exception as exc:  # noqa: BLE001
            _rec("A", f"未认证 {method} {path}", "ERR", "★需人工", type(exc).__name__)
            continue
        _rec("A", f"未认证 {method} {path}", r.status_code,
             "✓401" if r.status_code == 401 else f"⚠️实得{r.status_code}",
             "" if r.status_code == 401 else r.text[:80])

    # ── B. JWT 攻击
    now = int(time.time())
    h_a = {"Authorization": f"Bearer {a['token']}"}
    cases = [
        ("无 token", {}),
        ("Basic 方案", {"Authorization": f"Basic {a['token']}"}),
        ("Bearer 空串", {"Authorization": "Bearer"}),
        ("alg=none", {"Authorization": "Bearer " + _forge({"sub": str(a["id"]), "exp": now + 3600}, "", alg="none")}),
        ("默认占位密钥", {"Authorization": "Bearer " + _forge({"sub": "1", "exp": now + 3600},
                                                        "change-me-to-a-random-secret-key-in-production")}),
        ("空密钥", {"Authorization": "Bearer " + _forge({"sub": "1", "exp": now + 3600}, "")}),
        ("篡改签名", {"Authorization": "Bearer " + _forge({"sub": str(a["id"]), "exp": now + 3600},
                                                      "wrong", tamper=True)}),
    ]
    for name, headers in cases:
        try:
            r = rng.c.get(f"{rng.api}/auth/me", headers=headers)
        except Exception as exc:  # noqa: BLE001
            _rec("B", name, "ERR", "★需人工", type(exc).__name__)
            continue
        _rec("B", name, r.status_code, "✓401" if r.status_code == 401 else "✖ 未拦住", r.text[:80])

    # ── C. 垂直越权：学生 token 打管理端
    for path in ("/admin/users", "/admin/reports", "/admin/dashboard/overview", "/admin/system/providers",
                 "/admin/raw-data", "/admin/jobs", "/admin/matching/weights", "/admin/import"):
        r = rng.c.get(rng.base + "/api/v1" + path, headers=h_a)
        _rec("C", f"学生 token → {path}", r.status_code,
             "✓403" if r.status_code == 403 else "✖ 提权", r.text[:80])

    # ── C2. 自助接口提权 / 自锁死
    me = rng.c.get(f"{rng.api}/auth/me", headers=h_a).json()
    r = rng.c.put(f"{rng.api}/users/{me['id']}", headers=h_a, json={"role": "admin"})
    _rec("C", "自助改 role=admin", r.status_code, "✓403" if r.status_code == 403 else "✖ 提权", r.text[:80])

    # ── C3. 水平越权（需要库里先有别人的数据；没有则跳过）
    for path, label in ((f"/resume/{b['id']}", "他人简历"),
                        (f"/reports/records/{b['id']}", "他人报告"),
                        (f"/users/{b['id']}", "他人资料")):
        r = rng.c.get(rng.api + path, headers=h_a)
        ok = r.status_code in (403, 404)
        _rec("C", f"A 访问{label}", r.status_code, "✓403/404" if ok else "✖ 越权", r.text[:80])

    # ── D. 输入健壮性
    r = rng.c.put(f"{rng.api}/profile", headers=h_a, json={"resume_form": {"blob": "A" * (10 * 1024 * 1024)}})
    _rec("D", "10MB 单字段", r.status_code, "⚠️ 无体积闸门" if r.status_code == 200 else "✓有界", r.text[:60])
    if r.status_code == 200:
        rng.c.put(f"{rng.api}/profile", headers=h_a, json={"resume_form": {}})

    deep = cur = {}
    for _ in range(400):
        nxt = {}
        cur["x"] = nxt
        cur = nxt
    r = rng.c.put(f"{rng.api}/profile", headers=h_a, json={"resume_form": deep})
    _rec("D", "400 层嵌套", r.status_code, "⚠️ 5xx" if r.status_code >= 500 else "✓4xx", r.text[:60])
    rng.c.put(f"{rng.api}/profile", headers=h_a, json={"resume_form": {}})

    marker = "x' OR 1=1 -- /*sec*/"
    rng.c.put(f"{rng.api}/profile", headers=h_a, json={"resume_form": {"marker": marker}})
    stored = rng.c.get(f"{rng.api}/profile", headers=h_a).json().get("resume_form", {}).get("marker")
    _rec("D", "SQL 注入串存储-回读", 200, "✓仅存储未执行" if stored == marker else "⚠️被改写", "")
    rng.c.put(f"{rng.api}/profile", headers=h_a, json={"resume_form": {}})

    r = rng.c.put(f"{rng.api}/profile", headers={**h_a, "Content-Type": "application/json"},
                  content=b'{"resume_form": {"a":')
    _rec("D", "畸形 JSON", r.status_code, "✓422" if r.status_code == 422 else f"⚠️{r.status_code}", "")
    for p in ("/resume/abc", "/resume/999999999999999999999999"):
        r = rng.c.get(rng.api + p, headers=h_a)
        _rec("D", f"路径参数 {p}", r.status_code,
             "⚠️ 5xx" if r.status_code >= 500 else "✓4xx", r.text[:60])

    # ── E. 上传面
    for label, fn, content, mt in (("非 PDF", "a.txt", b"hello", "text/plain"),
                                   ("PE 伪装 PDF", "f.pdf", b"MZ\x90\x00" + b"\x00" * 100, "application/pdf"),
                                   ("空 PDF", "e.pdf", b"%PDF", "application/pdf"),
                                   ("11MB", "b.pdf", b"%PDF-1.4\n" + b"\x00" * (11 * 1024 * 1024), "application/pdf")):
        r = rng.c.post(f"{rng.api}/resume/upload", headers=h_a, files={"file": (fn, content, mt)})
        _rec("E", label, r.status_code,
             "⚠️ 5xx（未捕获异常）" if r.status_code >= 500 else
             ("✓拦截" if 400 <= r.status_code < 500 else "⚠️放行"), r.text[:80])

    codes = []
    for _ in range(14):
        codes.append(rng.c.post(f"{rng.api}/resume/upload", headers=h_a,
                                files={"file": ("r.txt", b"x", "text/plain")}).status_code)
    first = next((i for i, s in enumerate(codes) if s == 429), None)
    _rec("E", "连续 14 次限流", codes[-1], "✓429" if first is not None else "✖ 无限流",
         f"首次429=第{(first or 0) + 1}次")

    # ── F. 泄露面
    for path, h, label in ((f"/resume/{a['id']}", h_a, "自己的简历"),
                           ("/jobs", h_a, "岗位列表"),
                           ("/auth/me", h_a, "自身资料")):
        r = rng.c.get(rng.api + path, headers=h)
        hits = _leaks(r.text)
        _rec("F", f"{label} 响应扫描", r.status_code, "✓干净" if not hits else f"⚠️{hits}", r.text[:80])

    for p in ("/docs", "/redoc", "/openapi.json"):
        r = rng.c.get(rng.base + p)
        _rec("F", f"文档端点 {p}", r.status_code,
             "⚠️ 已暴露" if r.status_code == 200 else "✓关闭", "")

    r = rng.c.options(f"{rng.api}/profile", headers={"Origin": "http://evil.example.com",
                                                    "Access-Control-Request-Method": "GET"})
    acao = r.headers.get("access-control-allow-origin")
    _rec("F", "CORS 恶意源", r.status_code,
         "✖ 回显恶意源" if acao in ("*", "http://evil.example.com") else f"✓未回显({acao})", "")

    r = rng.c.get(f"{rng.api}/auth/me", headers=h_a)
    present = {k.lower() for k in r.headers}
    missing = [h for h in ("x-content-type-options", "x-frame-options", "content-security-policy",
                           "strict-transport-security") if h not in present]
    _rec("F", "安全响应头", r.status_code, f"⚠️缺失{missing}" if missing else "✓齐全", "")

    # ── H. 账号滥用
    spam = [rng.c.post(f"{rng.api}/auth/register",
                       json={"username": f"spam_{_rnd()}", "password": "Passw0rd!Sec"}).status_code for _ in range(8)]
    _rec("H", "批量注册 8 次", spam[-1], "⚠️ 无限流" if all(s == 201 for s in spam) else "✓有限流", str(spam))
    bad = [rng.c.post(f"{rng.api}/auth/login", json={"username": a["username"], "password": "wrong"}).status_code
           for _ in range(15)]
    _rec("H", "15 次错误密码", bad[-1], "⚠️ 无锁定" if not any(s == 429 for s in bad) else "✓有锁定", str(bad))
    r = rng.c.post(f"{rng.api}/auth/register", json={"username": f"weak_{_rnd()}", "password": "123456"})
    _rec("H", "6 位纯数字注册", r.status_code, "⚠️ 弱口令放行" if r.status_code == 201 else "✓拒绝", "")

    # ── I. 自锁死（victim 已在开头注册，避免被 H 段用尽注册配额）
    hv = {"Authorization": f"Bearer {victim['token']}"}
    r1 = rng.c.put(f"{rng.api}/users/{victim['id']}", headers=hv, json={"status": 0})
    r2 = rng.c.put(f"{rng.api}/users/{victim['id']}", headers=hv, json={"status": 1})
    _rec("I", "自助 status=0 后能否恢复", f"{r1.status_code}/{r2.status_code}",
         "⚠️ 可自锁死且无法自助恢复" if r1.status_code == 200 and r2.status_code == 403 else "✓不可自锁死",
         "禁用后恢复请求被 403（Account is disabled）")


def main() -> None:
    ap = argparse.ArgumentParser(description="API 安全靶场（自测工具）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("setup", help="创建/重建靶场数据库")
    s.add_argument("--dsn", default="postgresql://postgres:postgres@127.0.0.1:5432")
    s.add_argument("--db", default="career_planning_range")

    p = sub.add_parser("probe", help="对靶场实例跑攻击用例")
    p.add_argument("--base", default="http://127.0.0.1:18000")

    args = ap.parse_args()
    if args.cmd == "setup":
        asyncio.run(_setup(args.db, _parse_dsn(args.dsn)))
        return

    probe(Range(args.base))
    total = len(CASE_LINES)
    flagged = [ln for ln in CASE_LINES if "✖" in ln or "⚠️" in ln]
    print(f"\nSUMMARY|total={total}")
    print(f"SUMMARY|flagged={len(flagged)}")
    for ln in flagged:
        print("FLAG|" + ln)


if __name__ == "__main__":
    sys.exit(main())
