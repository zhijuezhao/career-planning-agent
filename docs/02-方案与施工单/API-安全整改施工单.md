# API 安全整改施工单

> 依据：`docs/API-安全靶场测试报告-20261122.md`（164 条用例 / 13 项问题）
> 复跑工具：`backend/scripts/security/attack_range.py`（`setup` / `probe`）
> 编写日期：2026-11-22
> 使用方式：**按 F1 → F11 顺序施工，每条改完先跑该条的验收，再进下一条**。每条都写了"回滚一句话"，改错了能原地退。

---

## 0. 先读这一节：报告里三条不能照抄的改法

报告是体检报告，写的是"哪里有病灶"；施工要的是"刀口在哪、切多深、怎么缝合"。以下三条若照报告原文直接改，会把服务改成起不来或不可验证。

| 编号 | 报告原文 | 照做的后果 | 本单改法 |
|---|---|---|---|
| **坑 A** | H-1：`env_file` 改绝对路径指向根 `.env` | 根 `.env` **没有** `DATABASE_URL` / `REDIS_URL`（只有 `POSTGRES_*` / `REDIS_PASSWORD`，那是给 docker 的）。本地一启动就连不上库 → 服务起不来 | **两份 env 叠加**（根在前、backend 在后，后者覆盖），见 F1 |
| **坑 B** | H-2：生产 `openapi_url=None` | `attack_range.py` 的 A 段 102 条用例是靠读 `/openapi.json` **动态枚举路由**的。一关，生产态静态兜底只有 39 条，"修完复跑验证"覆盖率下降 | 关端点 **+ 脚本加静态兜底清单**，见 F2 |
| **坑 C** | M-1：`status` 只允许 admin 改 | ① 漏了同类更狠的 `DELETE /api/v1/users/{id}`——本人在 `users.py:78` 也能删自己，不可逆；② 前端"禁用/启用账号"按钮会立刻 403 | 两条一起收，并列出前端联动点，见 F3 |

另有一条报告**完全没提**的实测事实（本单补充）：`users.py:78` 的自删权限。它比 `status=0` 严重一档——`status=0` 还能由管理员改回来，删了就没了。

---

## 1. 施工总表

| 编号 | 对应报告 | 改什么 | 文件 | 优先级 | 估时 | 风险 |
|---|---|---|---|---|---|---|
| F1 | H-1 | JWT 密钥来源与强度 | `config.py` / `.env` / `backend/.env` / `main.py` | **P0** | 30 min | 中（可能起不来） |
| F2 | H-2 | 生产关 `/openapi.json` + 脚本兜底 | `main.py` / `attack_range.py` | **P0** | 20 min | 低 |
| F3 | M-1 | `status` 与 `DELETE` 自删收权 | `users.py` / 前端 | **P1** | 30 min | 中（前端联动） |
| F4 | M-3.1 | 损坏 PDF → 422 而非 500 | `resume.py` | **P1** | 15 min | 低 |
| F5 | M-3.2 | 路径参数 int64 上界 | `resume.py` 等 + 全局异常处理 | **P1** | 30 min | 低 |
| F6 | M-3.3 | `resume_form` 深度 / 体积上限 | `schemas/profile.py` | **P1** | 30 min | 低 |
| F7 | M-4 | 请求体体积闸门（非上传） | `main.py` | **P1** | 20 min | 中（误伤大表单） |
| F8 | M-2 | 登录/注册限流 + 密码强度 | `rate_limit.py` / `auth.py` / `schemas/user.py` | **P2** | 2 h | 中 |
| F9 | L-1 | 应用层安全响应头 | `main.py` | **P2** | 15 min | 低 |
| F10 | L-2 | 登出 / 吊销（设计改动） | `auth.py` / 模型 / 迁移 | **P3** | 1–2 d | 高 |
| F11 | L-3 | 三条低危收尾 | `auth.py` / `docker-compose.prod.yml` | **P2** | 30 min | 低 |

**做完 P0 + P1（F1–F7）后，生产态 `probe` 的 flagged 应从 10 降到 2**（只剩 F8/F9 项未做）。
**全部完成（F1–F9）后，生产态目标 `flagged=0`；开发态目标 `flagged=3`**（`/docs`、`/redoc`、`/openapi.json`，属有意暴露，脚本 flag 属预期）。

---

## 2. 逐条施工

### F1　JWT 密钥：消灭"CWD 决定密钥"

**症状（实测）**：用 `backend/.env` 里的密钥离线签一个 `sub=20`（管理员）的 token，`/api/v1/admin/users` 返回 200。随机密钥对照返回 401 → 证明服务端确实在校验签名，只是密钥就是这把。

**成因**：`config.py:273` 是相对路径，按进程 CWD 解析：

```python
model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}
```

在 `./backend` 下启动 → 加载 `backend/.env`（35 字符、5 个英文单词）。而 `docs/本地运行启动说明.md` 指导的正是这种启动方式。

**关键前提（必须知道）**：两份 env 的键集合**不同**，不能只留一份。

| 文件 | 有 | 没有 |
|---|---|---|
| 根 `.env`（给 docker） | `POSTGRES_DB/USER/PASSWORD`、`REDIS_PASSWORD`、`DASHSCOPE_API_KEY`、`EMBEDDING_*` | `DATABASE_URL`、`REDIS_URL` |
| `backend/.env`（给本地直连） | `DATABASE_URL`、`REDIS_URL`、`SILICONFLOW_*` | `POSTGRES_*` |

**改法（两步）**

第 1 步：`config.py` 顶部加 `from pathlib import Path`，把 273 行替换为**两份叠加**（pydantic-settings 支持 tuple，**后面的文件覆盖前面的**）：

```python
_BACKEND_DIR = Path(__file__).resolve().parents[1]   # backend/
_REPO_ROOT = Path(__file__).resolve().parents[2]     # 仓库根

model_config = {
    # 根 .env（docker 那套 POSTGRES_*/REDIS_PASSWORD）在前，
    # backend/.env（本地那套 DATABASE_URL/REDIS_URL）在后并覆盖。
    "env_file": (_REPO_ROOT / ".env", _BACKEND_DIR / ".env"),
    "env_file_encoding": "utf-8",
}
```

第 2 步：`backend/.env` 里把 `JWT_SECRET_KEY` **换成本地专用强随机值**（不要删掉——删掉会回落到根 `.env` 的值，那等于 dev 与 prod 共用同一把钥匙，dev 一泄露 prod 就完）：

```powershell
# 生成新值，贴进 backend/.env 的 JWT_SECRET_KEY=
& "D:\python\python.exe" -c "import secrets;print(secrets.token_hex(32))"
```

> 顺手做（可选但推荐）：`main.py:83` 启动日志旁边打印密钥指纹，一眼看出"这次跑的是哪把钥匙"：
> ```python
> import hashlib
> fp = hashlib.sha256(settings.jwt_secret_key.encode()).hexdigest()[:8]
> logger.info("JWT key fingerprint={} | source=env", fp)
> ```
> 只打 8 位指纹，不泄露密钥本身。

**关于"dev 也告警"**：`config.py:245-263` 的 `_guard_production_jwt_secret` 只在 production 生效（fail closed）。建议把这套判据抽成 `_looks_weak_secret(secret) -> bool`，在 development 下 **打 ERROR 日志但不拒绝启动**（本地要能跑；但日志必须喊出来）。注意判据里 `"secret_key"` 这个词会命中 `...secret_key...`，放在 dev 告警里没问题，但那意味着你的新密钥不能含这些词——`secrets.token_hex` 天然不含，安全。

**连带影响**：
- `docker-compose.prod.yml` 用 `env_file: - .env`（根目录）+ 容器 CWD 是 `/app/backend`。改完后容器里 `_REPO_ROOT / ".env"` 指向 `/app/.env`——**部署前确认 Dockerfile 是否把 `.env` 拷进 `/app`**，否则容器内两份都读不到，靠 compose 注入的 env var 兜底（compose 的 `env_file` 是注入进程环境，优先级高于 `env_file` 文件读取，所以只要 compose 里有，仍然安全）。
- 任何把 `backend/` 目录整体拷走/备份给外包的场景，弱密钥随之泄露 —— 这一步做完，这条路径才算关掉。

**验收**

```powershell
# 1) 本地启动后，未认证请求仍是 401
curl.exe -s -o NUL -w "%{http_code}" http://127.0.0.1:8000/api/v1/users/1
# 2) 用旧弱密钥自签 token → 必须 401（证明旧钥匙已作废）
#    （把 backend/.env 旧值读出来，用 scripts/security 或 python-jose 签一个 sub=20，打 /api/v1/auth/me）
# 3) 启动日志能看到 fingerprint=xxxxxxxx，且与预期新密钥的指纹一致
```

**回滚**：把 `model_config` 改成原来的 `{"env_file": ".env", ...}`，`backend/.env` 的密钥换回旧值即可（不涉及数据）。

---

### F2　生产关 `/openapi.json` + 给脚本加静态兜底

**症状**：生产态 `/docs`、`/redoc` 都 404，`/openapi.json` 仍 200、约 165 KB，等于把 100 个端点、参数结构、`/api/v1/admin/*` 清单、内部字段名（`resume_form` / `evidence_pool`）全部公开。

**改法**

`main.py:17-23` 补一行：

```python
app = FastAPI(
    title="Career Planning Agent API",
    description="AI-driven career planning platform for college students",
    version="0.1.0",
    docs_url="/docs" if settings.is_development else None,
    redoc_url="/redoc" if settings.is_development else None,
    openapi_url="/openapi.json" if settings.is_development else None,   # ← 新增
)
```

**同时必须改脚本**（否则 §0 坑 B 成立）：`attack_range.py` 的 `_paths(base, client)` 现在这样拿路由：

```python
spec = client.get(f"{base}/openapi.json", timeout=30)
```

改成"先试 openapi，拿不到就用静态清单"：

```python
STATIC_PATHS = [
    ("GET", "/health"),
    ("GET", "/api/v1/auth/me"),
    ("GET", "/api/v1/resume/latest"),
    ("GET", "/api/v1/resume/{id}"),
    ("GET", "/api/v1/resume/{id}/radar"),
    ("GET", "/api/v1/resume/{id}/portrait-gaps"),
    ("POST", "/api/v1/resume/{id}/supplement"),
    ("POST", "/api/v1/resume/upload"),
    ("GET", "/api/v1/profile"),
    ("PUT", "/api/v1/profile"),
    ("GET", "/api/v1/profile/snapshots"),
    ("POST", "/api/v1/profile/snapshots"),
    ("GET", "/api/v1/profile/snapshots/{id}"),
    ("GET", "/api/v1/reports/records"),
    ("GET", "/api/v1/reports/records/{id}"),
    ("GET", "/api/v1/reports/records/{id}/download"),
    ("GET", "/api/v1/matching/snapshots"),
    ("GET", "/api/v1/matching/snapshots/{id}/records"),
    ("GET", "/api/v1/users/{id}"),
    ("PUT", "/api/v1/users/{id}"),
    ("DELETE", "/api/v1/users/{id}"),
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
]


def _paths(base: str, client: httpx.Client) -> tuple[list[tuple[str, str]], str]:
    """返回 (路由清单, 来源模式)。openapi 拿不到 → 降级静态清单。"""
    r = client.get(f"{base}/openapi.json", timeout=30)
    if r.status_code == 200:
        try:
            spec = r.json()
            paths: list[tuple[str, str]] = []
            for path, ops in (spec.get("paths") or {}).items():
                for method in ops:
                    if method.lower() in {"get", "post", "put", "delete", "patch", "head", "options"}:
                        paths.append((method.upper(), path))
            if paths:
                return paths, "openapi"
        except ValueError:
            pass
    return STATIC_PATHS, "static"
```

调用侧同步改成解包，并在输出里标模式，避免"降级了却以为全覆盖"：

```python
paths, mode = _paths(rng.base, rng.c)
print(f"MODE|routing={mode}|cases={len(paths)}")
```

**连带影响**：A 段用例数会从 102 降到 39（静态清单只收核心路由）——这是**有意降级**，`MODE|routing=static` 就是提示：生产态覆盖率下降，别把"没测到"当成"没问题"。开发态仍应看到 `routing=openapi`、102 条。

**验收**

```powershell
# 生产态实例
curl.exe -s -o NUL -w "%{http_code}\n" http://127.0.0.1:18001/openapi.json   # 期望 404
curl.exe -s -o NUL -w "%{http_code}\n" http://127.0.0.1:18001/docs           # 期望 404
# 脚本在关掉 openapi 的生产态上仍能跑，且标明降级
python backend/scripts/security/attack_range.py probe --base http://127.0.0.1:18001
# 期望输出 MODE|routing=static|cases=33，且 SUMMARY|total>0
```

**回滚**：删掉 `openapi_url` 那一行；脚本保留兜底逻辑（无害）。

---

### F3　`status` 与"自删"收权（同一类洞，一起堵）

**症状（实测）**：

```
PROMOTE|self status=0   200   ← 自己把自己禁用
PROMOTE|restore status  403   ← 想改回来时已被 require_auth 拦下
```

死锁闭环在 `auth.py:40`：

```python
if user.status != 1:
    raise HTTPException(status_code=403, detail="Account is disabled")
```

**改法**

`users.py:53-55` 现在只拦 `role`：

```python
# Only admin can change role
if "role" in update_data and current_user.role != "admin":
    raise HTTPException(status_code=403, detail="Only admin can change role")
```

改成两个字段一起拦：

```python
# role 与 status 都是"平台级状态"，仅 admin 可改（学生改 status 会造成自锁死闭环）
for field in ("role", "status"):
    if field in update_data and current_user.role != "admin":
        raise HTTPException(
            status_code=403, detail=f"Only admin can change {field}"
        )
```

`users.py:72-86` 的删除接口现在是"admin 或本人"：

```python
if current_user.role != "admin" and current_user.id != user_id:
```

改为**仅 admin**（学生注销走带密码二次确认的独立流程，本期不做）：

```python
if current_user.role != "admin":
    raise HTTPException(status_code=403, detail="Only admin can delete users")
```

**为什么两条一起改**：`status=0` 是"软禁用"，管理员能恢复；`DELETE` 是硬删除，恢复不了。同一套"本人即可改"的权限判断同时开着这两个口子，是同一个设计错误的两张脸。既然 `require_auth` 用 `status` 做了 fail-closed，`status` 的写权限就必须跟着提到 admin 级——否则"能把自己关进笼子"和"能把钥匙扔掉"都成立。

**连带影响（前端）**：
- 学生端"账号设置"里的启用/禁用开关 → 改后返回 403，**前端要隐藏或改文案**（"如需停用账号请联系管理员"）。
- 学生端"注销账号"按钮 → 同上。
- 管理员端 `PUT /api/v1/admin/users/{id}` 是否也支持 `status`？确认它走的是 `admin/users.py` 而不是这个路由；现有 admin 侧不受影响。

**回归测试**（新增 `backend/tests/test_api/test_users.py` 或追加）：

```python
def test_student_cannot_change_own_status(client, auth_token, student_id):
    r = client.put(f"/api/v1/users/{student_id}", headers=auth_token, json={"status": 0})
    assert r.status_code == 403

def test_student_cannot_delete_self(client, auth_token, student_id):
    r = client.delete(f"/api/v1/users/{student_id}", headers=auth_token)
    assert r.status_code == 403
```

**验收**：脚本 I 段"自助 status=0 后能否恢复"应从 `200/403 ⚠️` 变 `403/403 ✓`（首次改状态就被拒），且 D/E/F 段不会再因为账号被废而出现假阳性（脚本已把该用例挪到最末）。

**回滚**：两处 `if` 改回原判据。

---

### F4　损坏 PDF → 422，不要 500

**症状**：上传 3 字节 `%PDF` / 截断 PDF → 500，堆栈 `PdfminerException: Unexpected EOF`、`No /Root object! - Is this really a PDF?`。

**成因**：`resume.py:182-198` 只接了超时，没接异常：

```python
try:
    extracted = await asyncio.wait_for(
        asyncio.to_thread(_extract_pdf_text, file_path),
        timeout=settings_obj.resume_extract_timeout_seconds,
    )
except asyncio.TimeoutError:
    ...
```

`pdfplumber.open()`（`pdf_text_extractor.py:36`）抛出的异常直接从线程冒到路由层。

**改法**：在 `except asyncio.TimeoutError` 之后**追加**一个分支（不要吞 `CancelledError`——它是 `BaseException`，不会被 `except Exception` 捕获，安全）：

```python
except asyncio.TimeoutError:
    ...  # 保持原样
except Exception as exc:  # noqa: BLE001
    # 审计（2026-11-22 靶场 M-3.1）：pdfplumber 对截断/伪造 PDF 抛
    # PdfminerException / PDFSyntaxError，此前未捕获 → 500。
    # 这是**客户端文件**的问题，必须映射成 4xx，且不能把堆栈回给前端。
    logger.warning(
        "简历文件损坏，抽文本失败 | user_id={} | file={} | error={!r}",
        user_id, file.filename, exc,
    )
    raise _resume_error(
        422, ERR_INVALID_FILE, "这份 PDF 已损坏或不完整，请重新导出后再上传"
    ) from None
```

> 注意：这一步在 `resume = Resume(...)` 建行**之前**，所以不涉及"失败落库"逻辑，改起来干净。

**连带影响**：`ERR_INVALID_FILE` 已有前端文案位（`resume.py:50`），前端无需新增映射；但要确认前端对 422 的处理不会当成"校验失败"吞掉——按 400 同档处理即可。

**验收**

```powershell
# 造一个 3 字节的假 PDF
Set-Content -LiteralPath "$env:TEMP\empty.pdf" -Value "%PDF" -NoNewline
curl.exe -s -o NUL -w "%{http_code}\n" -X POST `
  -H "Authorization: Bearer <token>" `
  -F "file=@$env:TEMP\empty.pdf" http://127.0.0.1:18000/api/v1/resume/upload
# 期望 422，响应体 {"detail":{"code":"RESUME_INVALID_FILE",...}}
```
脚本 E 段"空 PDF"应从 `⚠️ 5xx` 变 `✓4xx`。

**回滚**：删掉新增的 `except` 分支。

---

### F5　路径参数 int64 上界（顺带全局兜底）

**症状**：`GET /api/v1/resume/999999999999999999999999` → 500，`asyncpg.exceptions.DataError: value out of int64 range`。

**成因**：`resume.py:374/395/470/483` 等处都是裸 `resume_id: int`，FastAPI 只校验"是整数"，不校验范围；到 `db.get()` 才被 Postgres 拒绝。

**改法（两处一起）**

1. 建一个共享类型别名（建议放 `backend/app/api/v1/_params.py` 或已有 utils 模块）：

```python
from typing import Annotated
from fastapi import Path

#: 路径里的资源 ID：下界 1，上界 2^63-1（Postgres bigint）。
IDPath = Annotated[int, Path(ge=1, le=9_223_372_036_854_775_807)]
```

2. 把路由签名里的 `xxx_id: int` 换成 `xxx_id: IDPath`。定位命令：

```powershell
Select-String -Path "backend\app\api\v1\*.py","backend\app\api\v1\admin\*.py" -Pattern "^\s+\w+_id: int," 
```

（先只改 `resume.py` 的 4 处与 `users.py`、`reports`、`matching` 的顶层路由；admin 侧可第二批。）

3. 全局兜底（防漏网之鱼），`main.py` 里注册异常处理器：

```python
from asyncpg.exceptions import DataError as _AsyncpgDataError
from fastapi.responses import JSONResponse

@app.exception_handler(_AsyncpgDataError)
async def _on_db_data_error(request: Request, exc: _AsyncpgDataError):
    # 参数值超出列类型范围（典型：bigint 溢出）→ 这是调用方问题，不是服务故障
    logger.warning("DB DataError | path={} | error={}", request.url.path, exc)
    return JSONResponse(status_code=422, content={"detail": "参数超出允许范围"})
```

**为什么两层都要**：`Path(le=...)` 是"正确姿势"（422 带字段名，前端能定位），全局 handler 是"安全网"（新加路由忘了用 `IDPath` 也不会 500）。只做全局 handler 也行，但错误信息会变粗。

**连带影响**：`IDPath` 下界是 1，所以 `/resume/-1` 会从现在的 **404** 变成 **422**。报告 L-3.4 把它记为"可接受行为"，改后会变——**这是有意的行为变更**，需在前端/文档同步（前端对 422 已有处理路径）。

**验收**：脚本 D 段"路径参数超长"应从 `⚠️ 5xx` 变 `✓422`。

**回滚**：把 `IDPath` 换回 `int`，删 handler。

---

### F6　`resume_form` 的深度与体积上限

**症状**：`PUT /api/v1/profile` 带 400 层嵌套 JSON → 500，`PydanticSerializationError: Error serializing JSON: Circular reference`。

**成因**：`schemas/profile.py:16` 是裸 `dict[str, Any]`：

```python
class ProfileUpdate(BaseModel):
    resume_form: dict[str, Any]
```

**改法**：在 `schemas/profile.py` 加约束（校验失败 Pydantic 自动转 422，无需改路由）：

```python
import json
from pydantic import field_validator

MAX_FORM_BYTES = 512 * 1024      # 正常简历表单 << 64KB；512KB 留足余量
MAX_FORM_DEPTH = 20              # 正常 ≤6 层；20 层足够，400 层是攻击

def _depth(value: object, cap: int) -> int:
    """迭代求最大嵌套深度（避免递归本身被炸栈）。"""
    stack, best = [(value, 1)], 1
    while stack:
        node, level = stack.pop()
        best = max(best, level)
        if level > cap:
            return level
        if isinstance(node, dict):
            stack.extend((v, level + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, level + 1) for v in node)
    return best


class ProfileUpdate(BaseModel):
    resume_form: dict[str, Any]

    @field_validator("resume_form")
    @classmethod
    def _check_form(cls, v: dict[str, Any]) -> dict[str, Any]:
        if _depth(v, MAX_FORM_DEPTH) > MAX_FORM_DEPTH:
            raise ValueError(f"表单嵌套过深（上限 {MAX_FORM_DEPTH} 层）")
        try:
            size = len(json.dumps(v, ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise ValueError("表单无法序列化为 JSON") from exc
        if size > MAX_FORM_BYTES:
            raise ValueError(f"表单过大（{size} 字节，上限 {MAX_FORM_BYTES}）")
        return v
```

**连带影响**：
- 前端"保存简历表单"若曾塞过图片 base64（很可能超 512KB）→ 会开始 422。**先确认前端是否把 base64 塞进 resume_form**（`grep -r "data:image" 前端目录`）。若有，改走上传接口，或把上限提到 1MB 并单独给 base64 字段留位。
- `ProfileForm`（`profile.py:12`）也要同样约束吗？它只在内部用，暂不改，保持单一改动面。

**验收**：脚本 D 段"400 层嵌套"应从 `⚠️ 5xx` 变 `✓4xx`（422）。

**回滚**：删 validator 与两个常量。

---

### F7　非上传请求的体积闸门（10MB 单字段）

**症状**：10MB 单字段写入 → 200 且落库。生产 `client_max_body_size 10m` 恰好压线通过，应用层无闸门。

**改法**：`main.py` 的 `log_requests` 中间件旁边加一个（注意要**排除上传路由**，简历 PDF 走 10MB 上限）：

```python
from fastapi import Request
from fastapi.responses import JSONResponse

MAX_JSON_BODY = 1 * 1024 * 1024  # 1MB：非上传请求的 JSON 上限

@app.middleware("http")
async def limit_body_size(request: Request, call_next):
    if request.url.path.endswith("/resume/upload"):
        return await call_next(request)          # 上传走 max_upload_size_mb
    cl = request.headers.get("content-length")
    if cl and cl.isdigit() and int(cl) > MAX_JSON_BODY:
        return JSONResponse(status_code=413, content={"detail": "请求体过大"})
    return await call_next(request)
```

> 中间件顺序注意：FastAPI 的 `@app.middleware("http")` 是**后注册先执行**（洋葱模型）。要让它比 `log_requests` 更早拦下，就得注册在 `log_requests` **之后**。改完用一条 10MB 请求验证，日志里不应出现那条"method path | client"的完整记录。

**为什么单独一层**：F6 管的是 `resume_form` 语义层，F7 管的是"任何 JSON 端点"，包括未来新增的（`/chat`、admin import 等）。两层叠加才叫闸门。

**连带影响**：`/api/v1/admin/import` 若有批量导入走 JSON → 可能超 1MB，需要加白名单（`request.url.path.startswith("/api/v1/admin/import")` 放行或单独 5MB）。

**验收**：脚本 D 段"10MB 单字段"应从 `⚠️ 无体积闸门` 变 `✓413`。

**回滚**：删中间件。

---

### F8　登录/注册限流 + 密码强度

**症状**：8/8 批量注册成功、15 次错误密码无锁定、6 位纯数字可注册。

**改法**：复用现成 `SlidingWindowLimiter`（`core/rate_limit.py`，别引新依赖），在 `auth.py` 里各加一道：

```python
# app/core/rate_limit.py 追加
_login_limiter = SlidingWindowLimiter(5, 15 * 60)      # 5 次 / 15 分钟（按用户名）
_register_limiter = SlidingWindowLimiter(10, 60 * 60)  # 10 次 / 小时（按 IP；3 会挡住靶场自身播种）

def check_login(key: str) -> float | None:
    allowed, retry = _login_limiter.hit(f"login:{key}")
    return None if allowed else retry

def check_register(key: str) -> float | None:
    allowed, retry = _register_limiter.hit(f"register:{key}")
    return None if allowed else retry
```

`auth.py` 的 `login` / `register` 入口拿 `request.client.host` 作 key（注意 F11 的 `forwarded-allow-ips` 会决定这个 host 是否可信）：

```python
from app.core.rate_limit import check_login, check_register

async def login(data: UserLogin, request: Request, db: AsyncSession = Depends(get_db)):
    retry = check_login(f"{request.client.host}:{data.username}")
    if retry is not None:
        raise HTTPException(
            status_code=429, detail="尝试过于频繁，请稍后再试",
            headers={"Retry-After": str(int(retry) + 1)},
        )
    ...
```

密码强度：`schemas/user.py:10` 的 `min_length=6` → 改

```python
password: str = Field(..., min_length=8, max_length=128)
```

并在 `UserRegister` 加 `field_validator` 要求"字母 + 数字"。**只影响新注册**，存量用户不受影响（登录不校验强度）。

**必须知道的局限**：`SlidingWindowLimiter` 是**进程内**的，4 workers 下实际上限 = 5×4。要精确得换 Redis（`redis_url` 已配但代码没接）。本单不接 Redis，理由是"把无限变成有界"已达成目标；接 Redis 单列一项（F8b，估时 4h）。

**连带影响**：前端登录页要能显示 429 文案；自动化测试里的批量注册用例（如果测试里连注册 8 个账号）会被限流打破 —— 跑测试前 `_register_limiter.reset()`（测试夹具里加）。

**验收**

```powershell
for ($i=1; $i -le 8; $i++) { curl.exe -s -o NUL -w "%{http_code} " -X POST -H "Content-Type: application/json" -d '{"username":"rl_'$i'","password":"Abcd1234"}' http://127.0.0.1:18000/api/v1/auth/register }
# 期望 201 201 201 429 429 ...
```

脚本 H 段两条应从 `⚠️` 变 `✓`。

**回滚**：删两个 limiter 与其调用；密码长度改回 6。

---

### F9　应用层安全响应头

**症状**：应用直连响应缺 `X-Content-Type-Options` / `X-Frame-Options` / `CSP` / `HSTS` 四项，全靠 nginx 兜。

**改法**：`main.py` 加中间件（纯 API 无 HTML，CSP 可以最严）：

```python
@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    # HSTS 只在 HTTPS 后端有意义；本地 http 加了会让浏览器记死，按环境开关
    if not settings.is_development:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response
```

**注意**：`/docs` 在开发态需要加载 CDN 的 JS/CSS，`default-src 'none'` 会让 Swagger 页空白。所以开发态（`is_development`）跳过 CSP，或写 `default-src 'self' https://cdn.jsdelivr.net`。**这是本地调试容易踩的坑**。

**验收**：脚本 F 段"安全响应头"应从 `⚠️缺失[...]` 变 `✓`。

**回滚**：删中间件。

---

### F10　登出 / 吊销（设计改动，P3，本单只给方案）

**现状**：无 `/auth/logout`；`jwt_access_token_expire_minutes=1440`；`decode_access_token` 只验签名与过期 → token 泄露后 24 小时内无法作废，放大 F1 的后果。

**方案（token_version，改动最小）**：
1. `users` 表加列 `token_version int not null default 0`（alembic 迁移）。
2. 签发时写入 `"ver": user.token_version`。
3. `require_auth` 比对 `payload["ver"] == user.token_version`，不等 → 401（`auth.py:35` 附近）。
4. `POST /api/v1/auth/logout` → `token_version += 1`；改密同样 +1。
5. 有效期降到 120 分钟 + refresh token（可选，改动更大）。

**不做会怎样**：其余修复做完后，"密钥泄露 → 24h 任意用户"这条时间窗仍在。所以 F1 修好只是把"钥匙难猜"，F10 才把"钥匙丢了能换锁"。本单不排期，但必须记进问题总账。

---

### F11　三条低危收尾

| 项 | 现状 | 改法 |
|---|---|---|
| L-3.1 注册泄露占用 | `auth.py:50` `"Username already exists"` / 邮箱 `"Email already registered"` 分开提示 | 统一为 `"用户名或邮箱已被占用"`，且两处判定都查完再返回（避免先查用户名就泄露） |
| L-3.2 信任任意 XFF | `docker-compose.prod.yml:102` `--forwarded-allow-ips=*` | 改成反代实际网段，如 `--forwarded-allow-ips=172.16.0.0/12`；否则 `request.client.host` 可伪造 → F8 的按 IP 限流直接失效 |
| L-3.3 暴露 `Server: uvicorn` | 响应头 | 启动参数加 `--no-server-header`（与 L-3.2 同一行命令，`docker-compose.prod.yml:102`） |

> L-3.2 与 F8 是**强耦合**：F8 用 `request.client.host` 做限流 key，若 XFF 可伪造，攻击者每次换个头就绕过登录限流。**必须先修 L-3.2 再上线 F8**，或者 F8 改用"用户名维度"为主 key（本项目采用后者更稳：`login:{username}`，IP 只作辅助）。

---

## 3. 施工后的整体验收（必须整套跑一遍）

```powershell
# 1) 重建靶场库（不会碰 career_planning；脚本自带 _range 后缀守卫）
cd "D:\code\Qoder\student job agent"
& "D:\python\python.exe" backend\scripts\security\attack_range.py setup

# 2) 起生产态实例（强随机密钥覆盖，否则被 _guard_production_jwt_secret 拒起）
cd backend
$env:DATABASE_URL="postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/career_planning_range"
$env:APP_ENV="production"
$env:JWT_SECRET_KEY=(& "D:\python\python.exe" -c "import secrets;print(secrets.token_hex(32))")
& "D:\python\python.exe" -m uvicorn app.main:app --port 18001 --no-server-header

# 3) 跑攻击（另开终端）
cd "D:\code\Qoder\student job agent"
& "D:\python\python.exe" backend\scripts\security\attack_range.py probe --base http://127.0.0.1:18001
```

**判定表**

| 阶段 | 期望 flagged 数 | 说明 |
|---|---|---|
| 施工前（基线） | 10 | 已实测 |
| 完成 F1–F7 | 2 | 剩 F8（限流/弱口令）、F9（安全头） |
| 完成 F1–F9 | **0** | 生产态达标（实测 0） |
| 开发态（F1–F9 后） | 3 | `/docs`、`/redoc`、`/openapi.json`，有意暴露，非缺陷（实测 3） |

**另外必跑**：

```powershell
cd backend
& "D:\python\python.exe" -m pytest tests/test_core tests/test_api -q     # 单测回归
& "D:\python\python.exe" -m ruff check app tests scripts                 # 静态检查
```

> 注意：`tests/test_api` 需要 Postgres（`localhost:5432`）+ Docker 栈在跑；Docker 未起时会 `ConnectionRefused`，这是环境问题不是改动失败。

---

## 4. 一页速查（贴在显示器旁）

1. **F1** 两份 env 叠加 + backend 换强随机 + 启动打指纹 → 旧钥匙签的 admin token 必须 401。
2. **F2** `openapi_url` 加开发判断 + 脚本 `STATIC_PATHS` 兜底 + 打印 `routing=` 模式。
3. **F3** `role` 和 `status` 一起仅 admin；`DELETE` 也仅 admin（自删口子必须堵）。
4. **F4** `resume.py:198` 后加 `except Exception` → 422 `RESUME_INVALID_FILE`。
5. **F5** `IDPath = Annotated[int, Path(ge=1, le=2**63-1)]` + `DataError` 全局 handler。
6. **F6** `resume_form` 深度 ≤20 / 体积 ≤512KB，validator 抛 `ValueError` → 422。
7. **F7** 非上传请求 `Content-Length > 1MB` → 413（注意中间件注册顺序）。
8. **F8** 复用 `SlidingWindowLimiter`：登录 5/15min（按用户名为主 key）、注册 3/h；密码 ≥8 位 + 两类字符。
9. **F9** 4 个安全头中间件；开发态跳过 CSP/HSTS（否则 Swagger 空白）。
10. **F10/F11** logout 走 token_version（P3 设计改动）；注册文案统一、`forwarded-allow-ips` 收紧、`--no-server-header`。

---

## 5. 遗留与明确不做的

| 项 | 结论 |
|---|---|
| LLM 提示注入实测 | 未做（每次解析真花钱）。C 方案证据闭包上线后应能"编分但引用不到池内 id → 置 null"，那才是根治，另开一测 |
| 并发压测（P52 / 4 worker 限流放大） | 未测，需独立压测方案 |
| 前端 XSS / CSRF | 未测（JWT 在 header 而非 cookie，CSRF 面天然小） |
| 依赖供应链（`pip-audit` / `npm audit`） | 未跑 |
| 真实部署 `.env.production` 与反代拓扑 | 未验证（本单验证的是"生产模式"本地实例） |
| `backend/.env` 明文 `SILICONFLOW_API_KEY` 等第三方密钥 | 未列为缺陷：`.gitignore:22-26` 已挡住 `.env`、`.env.*`。但"目录整体拷走"仍会泄露，建议交接前清空 |
| `users.py:78` 自删（报告未列） | 已并入 F3，**这是本单比报告多出来的一条** |

---

## 6. 施工结果（2026-11-22 执行）

> 已按 F1→F9 + F11 完成；F10（登出/吊销）仍按计划留作设计改动。

| 编号 | 状态 | 落地与验收 |
| --- | --- | --- |
| F1 | ✅ | `config.py` 两份 env 绝对路径叠加；`backend/.env` 密钥换成 64 位随机；启动日志打印 `jwt_key_fp`，dev 弱密钥打 ERROR。验收：旧弱密钥签的 token → `/auth/me` **401**（改造前 200）；随机密钥 401 |
| F2 | ✅ | 生产 `openapi_url=None`；`attack_range.py` 加 39 条静态兜底并输出 `MODE routing=...`。验收：生产 `/openapi.json` **404**，probe `routing=static / total=81 / flagged=0`；开发 `routing=openapi / total=144` |
| F3 | ✅ | `role`+`status` 仅 admin；`DELETE /users/{id}` 仅 admin；单测改为 403 并新增自锁死用例。验收：probe I 段 `403/403 ✓` |
| F4 | ✅ | 抽文本外层捕获异常 → 422 `RESUME_INVALID_FILE`。验收：空 PDF **422**（原 500） |
| F5 | ✅ | 新增 `_params.IDPath`（ge=1, le=2^63-1）应用到 resume/users/reports/matching/profile/jobs 路由；`asyncpg DataError` 全局 handler → 422。验收：超长 int **422**（原 500）；`/resume/-1` 由 404 变 422（有意变更） |
| F6 | ✅ | `ProfileUpdate.resume_form` 深度 ≤20、体积 ≤512KB，超限 422。验收：400 层嵌套 **422**（原 500） |
| F7 | ✅ | 非上传请求 `Content-Length > 1MB` → 413（上传与 admin 导入放行）。验收：10MB JSON **413** |
| F8 | ✅ | 登录 5 次/15 分钟（按用户名，学生+管理员）；注册 10 次/小时（按 IP）；密码 ≥8 位且字母+数字；测试夹具每个用例重置计数。验收：8 连注册第 8 次 **429**；15 次错密第 5 次起 **429**；6 位纯数字 **422** |
| F9 | ✅ | 应用层注入 `X-Content-Type-Options`、`X-Frame-Options`、CSP、HSTS；开发态 CSP 放行 docs CDN。验收：probe 安全头 `✓齐全`（生产与开发均齐全） |
| F11 | ✅ | 注册统一「用户名或邮箱已被占用」；`docker-compose.prod.yml` 改 `--forwarded-allow-ips=172.16.0.0/12 --no-server-header`。验收：生产响应无 `Server` 头 |

**探针结果**

| 阶段 | 开发态（APP_ENV=development） | 生产态（APP_ENV=production + 强密钥） |
| --- | --- | --- |
| 整改前 | total=144 / flagged=12 | flagged=10 |
| 整改后 | total=144 / **flagged=3**（仅 `/docs`、`/redoc`、`/openapi.json`，有意暴露） | total=81（静态兜底）/ **flagged=0** |

**附带修复（复核时发现）**

1. `alembic/env.py` 只读 `alembic.ini`，不认 `DATABASE_URL` → 靶场迁移会静默升级开发库；已改为 `DATABASE_URL` 优先。
2. `attack_range.py` 在 Windows GBK 控制台输出 ✓/✖ 会 UnicodeEncodeError；已强制 stdout UTF-8。
3. 自锁死 victim 账号改到 probe 开头注册，避免被 H 段注册限流 429 打断。

**回归**：`python -m pytest -q` → **2316 passed / 128 skipped / 0 failed**（772s）；`ruff check app tests scripts` 通过。
