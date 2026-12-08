# Admin 管理端改造计划（A → B）

> **日期**：2026-09-20
> **BASE commit**：`59475e9`（master）
> **目标分支**：`feat/admin-console`
> **决策来源**：2026-09-20 与用户逐条确认（见 §0）
> **执行方式**：每步实现 → 出证据 → **等用户审查通过** → 精确 commit → 下一步

---

## 0. 冻结决策（用户已确认）

| # | 决策 | 内容 |
|---|---|---|
| D1 | 范围 | **A → B**。A = 打开即用闭环（空白页/登录/门禁/真实统计）；B = 对齐删表后的新数据模型（reports/matching 重建） |
| D2 | Career | **选项① 摘除**：删 admin 菜单 + 视图 + 路由 + 6 个 501 端点 + `schemas/admin.py` 里的 GrowthPath*/GrowthPlan* 死类；**保留** `career_path.py` / `growth_plan.py` 两个提示词文件（孤儿资产，注释标注） |
| D3 | 学生端 career | `/api/v1/career/*` 6 个端点**一并删除**（不留 501） |
| D4 | API 前缀 | 保留 `/api/v1/admin/*`；删除 nginx + vite 中**无人使用**的 `/admin-api` 死配置 |
| D5 | 流程 | 先计划 → 逐步实现；每步等用户审查；**每步一次精确 commit**；**严禁 `git add -A`** |
| D6 | 清场范围（**修正 item 5**） | 他人 in-progress 的 dirty 文件**不提交、不修改**（`auth.py` / `users.py` / `admin/import_module.py` / `docker-compose.yml`）；开工只做基线存档 + 每步精确 stage |
| D7 | 计划文件 | 本计划文件**不 commit**（仅本地参考） |
| D8 | S4 契约（已定） | **删除 `/match-stats`**，新增 **`/snapshot-stats`**（`total_snapshots` / `matched_snapshots` / `pending_snapshots`） |
| D9 | S6 契约（已定） | `/matching/results` → 改名 **`/matching/snapshots`** |

---

## 1. 目标（做完达到什么）

1. `http://localhost/admin/` 能正常显示（当前空白）。
2. 只有 `role=admin` 且 `status=1` 的账号能进入；未登录被守卫拦住；401 一律回 `/admin/login`。
3. Dashboard 计数为真实数据；系统健康取自 `app.state.scheduler`。
4. Reports 页基于 `report_records` 可用（列表 / 详情 / 下载 Word）。
5. Matching 页基于 `profile_snapshots` + `dimension_weights` 可用。
6. Career 死页面与 `Placeholder.vue` 死文件清除；管理端不再出现 501 红字。

**非目标（明确不做）**：岗位级匹配明细重建、结构化成长计划重建、审计日志、导入 pipeline 真实现（见 §7）。

---

## 2. 验证分档（每步都按此出证据）

### 档 1｜我自动做，贴结果给你
- `cd frontend/admin && npx vue-tsc -b` → 期望 exit 0
- `cd frontend/admin && npx vite build` → 期望成功
- `cd backend && D:\python\python.exe -m pytest tests/test_api -k admin -q` → 期望 0 failed / 0 error
- HTTP 探针：`/health`、`/admin/`、`/admin/assets/index-*.js`（**内容长度必须远大于 692**）
- **bundle 证据法**：抓线上（或 `vite preview` 的）JS，检查 `history:` 调用形态
  - 坏：`ZU=IU({history:tU(),...})`
  - 好：`history:tU(`/admin/`)`（参数出现）

### 档 2｜你只需看画面（每步我给 ≤5 条核对项）
包含：页面是否渲染、Console 是否无 `No match found`、Network 是否 200 且 Size 正常、登录/跳转行为、数据与 SQL 是否一致。

### 档 3｜只能你执行的 Docker 命令
```powershell
cd "D:\code\Qoder\student job agent"
docker compose up -d --build admin-frontend nginx
docker compose restart nginx        # 重建过 backend 后必须执行，见 docs/本地运行启动说明.md §9.5
docker exec career_nginx sh -c "ls /usr/share/nginx/html/admin"
```

### 两个会伪装成"空白页"的坑
1. nginx `try_files $uri $uri/ /admin/index.html` 会把**缺失的 JS/CSS** 也用 index.html 兜底 → **200 但只有 692 字节** → 浏览器报 `Failed to load module script: MIME type text/html`。**必须看长度/MIME**，不能只看状态码。
2. 静态站跑的是**镜像内构建产物**，不是本地源码。改完前端必须 `--build`，否则验到旧代码（实测：线上 `index-lFDnLvnD.js` ≠ 本地 dist `index-Cy_3pMyy.js`）。

---

## 3. 开工前基线（2026-09-20 实测，作为回归对照）

| 项 | 基线值 |
|---|---|
| admin 前端 `vue-tsc -b` | **exit 0**（构建链路正常） |
| `pytest tests/test_api -k admin` | **69 passed / 5 ERROR**（ERROR 为 event-loop 测试基建问题，见 S1） |
| `http://localhost:8002/health` | 200 |
| `http://localhost/admin/` | 200，692 字节，引用 `/admin/assets/index-lFDnLvnD.js` |
| 线上 bundle 路由创建点 | `ZU=IU({history:tU(),`... → **无参调用 = 空白页根因** |
| 线上 bundle 中 `'/admin/'` | 仅出现于 `JU=function(e){return`/admin/`+e}`（Vite chunk URL 拼接） |
| 501 端点 | 16 个（career 6 / matching 5 / reports 4 / dashboard 1） |
| 未提交改动 | 见 §5 不动清单 |

---

## 4. 步骤（每步 = 一次审查 + 一次 commit）

### S0｜空白页急救 + 代理与死配置清理 — P0

| 文件 | 改法 |
|---|---|
| `frontend/admin/src/router/index.ts` | `createWebHistory(import.meta.env.BASE_URL)`；补 `{ path: '/:pathMatch(.*)*', redirect: '/dashboard' }` |
| `frontend/admin/src/api/request.ts` | 401 跳转 `window.location.href = `${import.meta.env.BASE_URL}login`` |
| `frontend/admin/vite.config.ts` | `/api` 代理目标 `8001` → **`8002`**（Docker 后端宿主口）；删除 `/admin-api` 段（D4） |
| `nginx/conf.d/default.conf` | 删除 `location /admin-api/`（D4） |

**验收**
- 档1：build 通过；`npx vite preview` 后抓 bundle 确认 `history:` 带 `/admin/` 参数；`/admin/` 200 且 JS 长度正常
- 档2：打开 `/admin/` 出现侧边栏 + 顶栏；地址跳 `/admin/dashboard`；Console 无 `No match found`；手输 `/admin/xxx` 落到 dashboard
- **风险**：不重建镜像时线上不变（档3）

### S1｜测试基建：消灭 event-loop ERROR（让门禁可信）

**现状**：11 个 `tests/test_api/test_admin_*.py` 各自 `asyncio.new_event_loop()` + `loop.close()`，并使用**应用池化引擎** `async_session_factory` → asyncpg 连接跨 loop 复用 → `Event loop is closed`。

**改法（先最小，再抽公共）**
1. 首选：新增 `backend/scripts/seed_admin.py`（**自带独立 engine**，不依赖应用 engine），测试改为 subprocess 调用它 provision 管理员 → 彻底删掉 fixture 里的 loop 黑魔法。
2. 兜底（若不想引入脚本依赖）：11 个文件的 `async_session_factory` → `test_session_factory`（NullPool），`loop.run_until_complete(...)` → `asyncio.run(...)`。

**验收**：`pytest tests/test_api -k admin -q` → **0 ERROR**，通过数与基线一致（≥69）
**风险**：机械 diff 触及 11 个测试文件；S2 的 seed 脚本先在此步落地最省事

### S2｜管理员登录 + 前端守卫 + 管理员引导 — P0

**后端**

| 文件 | 改法 |
|---|---|
| `backend/app/api/v1/admin/auth.py` | 新增 `router = APIRouter()` + `POST /login`：入参 `UserLogin` → 校验 `role == "admin"` 且 `status == 1` → 复用 `create_access_token` / `TokenResponse`；非管理员 403「非管理员账号」 |
| `backend/app/api/v1/admin/__init__.py` | `include_router(admin_auth.router, prefix="/auth", tags=["admin-auth"])`；其余 10 个 router 原样不动 |
| `backend/scripts/seed_admin.py` | 新建，幂等：不存在则建、已存在则提权/改密；账号来源 `--username/--password` 或 `ADMIN_USERNAME/ADMIN_PASSWORD` |

**前端**

| 文件 | 改法 |
|---|---|
| `src/views/Login.vue` | 改打 `/v1/admin/auth/login` |
| `src/stores/auth.ts` | localStorage 键位改 `admin_token` / `admin_username`（与学生端隔离） |
| `src/api/request.ts` | 读 `admin_token`；401 清 token + 跳 `/admin/login` |
| `src/router/index.ts` | `beforeEach`：非 `/login` 且无 token → `/login` |
| `src/layouts/AdminLayout.vue` | 顶栏显示真实用户名；退出清 `admin_token` 并跳 `/admin/login` |

**验收**
- 后端：学生账号登录 admin 端点 → 403；admin → 200 带 token；用该 token 调 `/api/v1/admin/dashboard/health` → 200
- 档2：未登录 `/admin/dashboard` → 跳 `/admin/login`（**不再**跳学生端）；学生账号被拒并有明确提示；admin 登录成功；F5 保持；退出回登录页
- 测试：`test_admin_auth.py` 增补 3 条（admin 成功 / student 403 / 无 token 401/422）

### S3｜Career 摘除（admin + 学生端）— D2 + D3

**删除**
- `backend/app/api/v1/admin/career.py`（整文件）
- `backend/app/api/v1/career.py`（整文件，学生端）
- `backend/app/schemas/career.py`
- `backend/tests/test_api/test_admin_career.py`
- `backend/tests/test_api/test_career.py`（已是 12 skipped 死文件）
- `backend/tests/test_core/test_path_planner.py`（已 skip + 延迟 import，功能全删）
- `frontend/admin/src/views/Career.vue`
- `frontend/admin/src/views/Placeholder.vue`（死文件，无路由/布局引用）

**修改**

| 文件 | 改法 |
|---|---|
| `backend/app/api/v1/admin/__init__.py` | 删 career import + include_router |
| `backend/app/api/v1/__init__.py` | 删 career import + include_router |
| `backend/app/schemas/admin.py` | 删 `GrowthPathResponse/GrowthPathListResponse/GrowthPlanResponse/GrowthPlanListResponse` 4 个死类 |
| `backend/tests/test_core/test_schemas.py` | `from app.schemas.career import ...` 改 try/except（沿用该文件既有 matching 写法） |
| `frontend/admin/src/router/index.ts` | 删 career 路由块 |
| `frontend/admin/src/layouts/AdminLayout.vue` | 删「职业路线」菜单项 + `TrendCharts` import |
| `docs/API.md` | 删/标注 career 段（学生端与管理端） |

**有意保留**
- `backend/app/core/llm/prompts/career_path.py`、`growth_plan.py`：加注释「当前无引用，保留待未来结构化成长计划立项」

**验收**
- 档1：`pytest -k admin` 绿；`python -c "import app.main"` 通过；`GET /api/v1/admin/career/paths` → **404**（非 501）；`GET /api/v1/career/paths` → 404
- 档2：侧边栏少了「职业路线」；手输 `/admin/career` 落到 dashboard
- **注意**：`frontend/student` 的 `/career` 是**新业务区「职业报告」前端路由**，与本次无关，**不动**（见 §5）

### S4｜Dashboard 真实数据 + system-health 修正 — B

| 文件 | 改法 |
|---|---|
| `backend/app/api/v1/admin/dashboard.py` | `/overview`：`total_matches` = `count(profile_snapshots where matched_at is not null)`；`total_reports` = `count(report_records)`；`/system-health` 改为读 `app.state.scheduler`（与 `system.py` 一致，不再自己 new AdaptiveScheduler） |
| `backend/app/api/v1/admin/users.py` | `get_user_stats`：`match_count` / `report_count` 改为真实计数（原为字面 0） |
| `backend/app/schemas/admin.py` | 视契约决策调整（见下） |
| `frontend/admin/src/views/Dashboard.vue` | 若 `match-stats` 契约变更则同步（当前未调用该端点） |
| `backend/tests/test_api/test_admin_dashboard.py` | `test_match_stats` 断言从 501 → 新契约 |

**契约（已定，D8）**
- `/match-stats`（`MatchStats{avg_score,total_matches,feedback_count}`）在新模型下：匹配明细不落表、分数字段无数据源
  → **建议：删除 `/match-stats`，新增 `/snapshot-stats`**（`{total_snapshots, matched_snapshots, pending_snapshots}`），语义干净、无假数据

**验收**：档1 测试绿；档2 dashboard 6 张卡与 SQL 一致
```powershell
docker exec -it career_postgres psql -U postgres -d career_planning -c "select (select count(*) from users) users, (select count(*) from job_profiles) jobs, (select count(*) from report_records) reports, (select count(*) from profile_snapshots where matched_at is not null) matched;"
```

### S5｜Reports 重建（基于 `report_records`）— B

**后端 `backend/app/api/v1/admin/reports.py` 全量重写**
- `GET ""`：列表 + `user_id`/关键字过滤 + 分页 → 新 schema `AdminReportSummary{id,user_id,profile_snapshot_id,serial_no,description,version,created_at}`
- ⚠️ **雷区**：`ReportRecord.version` 是抛 `NotImplementedError` 的 property，**禁止** `model_validate` 直接读它 → version 必须用 `report_service.record_version()` 或批量子查询计算（避免 N+1）
- `GET /{id}`：明细（含 `report_text`、`word_file_path`）
- `GET /{id}/download`：复用 `report_service.ensure_report_word(rec, db)` + `FileResponse`，文件名参照学生端 `生涯发展报告_v{version}_{serial_no}.docx`
- `DELETE /{id}`：删记录（可选同时删 Word 文件）

**前端 `src/views/Reports.vue`**
- 字段对齐新 schema
- 下载改为带 Authorization 头：`request.get(url, { responseType: 'blob' })` + `URL.createObjectURL`，**废弃 `?token=` 方式**（后端 `require_admin` 只读 Authorization 头）

**测试**：`test_admin_reports.py` 501 断言 → 新用例（列表/详情/下载/删除/非 admin 403）

**验收**：档1 测试绿；档2 列表有真实记录、点击下载得到 `.docx`

### S6｜Matching 重建（`profile_snapshots` + `dimension_weights`）— B

| 文件 | 改法 |
|---|---|
| `backend/app/api/v1/admin/matching.py` | 删 `/results*`（3 个）与 `/feedbacks*`（2 个）501 端点；新增快照列表/详情；**`/weights*` 5 个端点原样保留**（已实现，表仍在） |
| `backend/app/schemas/admin.py` | 删 `MatchResult*` / `Feedback*` 死类；新增 `Snapshot*` 类型 |
| `frontend/admin/src/views/Matching.vue` | 删「反馈」tab；「匹配结果」tab 改为快照列表（用户ID/快照ID/是否已匹配/六维摘要/创建时间）；权重 tab 保留 |
| `backend/tests/test_api/test_admin_matching.py` | 删 feedbacks 用例；results 用例改快照 |

**契约（已定，D9）**
- 路径沿用 `/matching/results`（改动最小）→ **建议改为 `/matching/snapshots`**（"results" 在新模型中已不存在，语义干净）

**验收**：档1 测试绿；档2 快照列表有数据、权重可增删改

### S7｜导入模块接真实 pipeline — B 尾部，**待评估**

**现状**：`_process_import` 造 100 条假数据（`导入岗位_i`）；`status="processing"` 未 commit 即 `asyncio.create_task`；完成状态只 `flush` 不 `commit` → 竞态 + 状态可能不落库；SSE 复用请求 session。

**做法**：接 `app/core/job_agent/graphs/import_pipeline.py` 真实解析；进度落库；SSE 不复用请求 session。
**建议**：本步信息量大，待 S4–S6 完成后**单独出一份子计划**再执行。
**注意**：工作区已有他人对 upload 文件名的未提交修复（见 §5），本步不得覆盖。

---

## 5. 不动清单（严禁修改 / 严禁 stage）

| 路径 | 原因 |
|---|---|
| `backend/app/api/v1/auth.py`（dirty） | 他人 in-progress（`status` 校验），已由 bind mount 生效 |
| `backend/app/api/v1/users.py`（dirty） | 他人 in-progress（列表 admin-only + 越权校验） |
| `backend/app/api/v1/chat.py`、`backend/app/core/agent/nodes.py`（dirty） | 学生端 in-progress |
| `backend/app/api/v1/admin/import_module.py`（dirty） | 他人 upload 文件名修复；仅 S7 可能接触，且需先确认归属 |
| `docker-compose.yml`（dirty） | 他人 nginx 挂载 / `user: root` 修复 |
| `frontend/student/**` 全部 untracked（含 `src/api/career.ts`） | 学生端 Task 9–16 在跑；`src/api/career.ts` 目前**无人 import**，属他人未提交工作，留待其自行清理 |
| `backend/scripts/smoke_p0_p1.py`、`docs/**` 他人改动、根目录 `-A1` / `2` | 与本计划无关 |

### 对上一轮授权（item 5「清场提交」）的修正 — 需你确认

你已授权我"先把三处 admin 相关 dirty 改动单独提交"。查阅 `docs/HANDOFF-2026-09-18-switch-platform.md` 铁律后发现：这些文件被**明确标注为其他任务的 in-progress**，替其提交等于认领他人工作。
→ **本计划改为：不提交、不修改，必要时先问。**
→ 开工只做：`git status` 基线存档 + 每步精确 stage + commit 前 diff 复核。

---

## 6. 每步交付格式（固定）

1. 改动文件清单（`git status --short` 精确输出）
2. 档 1 证据（命令 + 输出摘要）
3. 档 2 核对表（≤5 条，给你点）
4. 待你确认项（若有契约决策）
5. 你说「过」→ 我精确 `git add <本步文件>` → commit（`feat(admin): ...` / `fix(admin): ...` / `refactor(admin): ...`）→ 进下一步

---

## 7. 遗留与后续（本轮不做，记录在案）

- 导入 pipeline 真实现（S7）
- 匹配看板图表（ECharts）在契约改为快照语义后重做
- 管理端操作审计日志（谁改了谁）
- 学生端 `/career` 前端路由（职业报告页）与无人引用的 `src/api/career.ts` 的清理归属学生端计划
- 岗位批量操作 / 条件导出
---

## 8. 执行台账（本地记录，计划文件不 commit）

### S0 空白页急救 — 状态：实现完成，等审查（未 commit）

| 检查 | 结果 |
|---|---|
| 改动文件 | `frontend/admin/src/router/index.ts`、`src/api/request.ts`、`vite.config.ts`、`nginx/conf.d/default.conf`（4 files, +11/-21） |
| `npx vue-tsc -b` | EXIT 0 |
| dev 转译 `router/index.ts` | `import.meta.env = {"BASE_URL": "/admin/"}`；`history: createWebHistory(import.meta.env.BASE_URL)`；`path: "/:pathMatch(.*)*"` → `redirect: "/dashboard"` |
| dev 转译 `api/request.ts` | `window.location.href = `${import.meta.env.BASE_URL}login`` |
| 浏览器画面（dev 5174） | 用户确认：**空白页消失，已看到页面** |

**过程中发现的额外问题（重要，后续步骤需处理）**：

1. `vite build` 在受限环境（禁止创建子进程）下必失败：`Error: spawn EPERM` @ Vite `optimizeSafeRealPathSync()` 的 `exec("net use")`。已在**未改动的学生端**复现同错 → 属环境问题，非代码问题；`.mjs` 配置与 `--import` 垫片两种绕法均无效。
2. 本地 `npx vite build` 需在**正常 shell** 执行；受限环境下产物不会更新（实测 dist mtime 不变、bundle 内 `history:tU()` 仍无参）。
3. **线上卷刷新契约**：`admin_frontend_dist` named volume 只在**首次为空**时从镜像拷贝内容，`docker compose up -d --build` **不会**刷新它 → 必须显式刷卷（见 §2 档 3 补充）。
4. 本地 dist 与线上 bundle 是两份不同产物（`index-Cy_3pMyy.js` vs `index-lFDnLvnD.js`）→ 一切"线上是否生效"的判断必须以**线上 bundle hash** 为准。

### S1–S6 已完成（全部已 commit）

| 步骤 | commit | 关键结果 |
|---|---|---|
| S1 测试基建 | `192b381` | 69 passed / **5 ERROR** → **74 passed / 0 ERROR**（NullPool + asyncio.run，12 文件） |
| S2 管理员门禁 | `43999cc` | `/admin/auth/login`（学生 403/密码错 401）+ 前端守卫 + token 键位独立 + `backend/scripts/seed_admin.py`（两种 CWD 可用） |
| S3 Career 摘除 | `bb72405` | 17 文件 **−1048 行**；OpenAPI 里 career 路径 0 条；活体 4 端点 501→404 |
| S4 Dashboard 真数据 | `b3bd17d` | 22 已匹配 / 33 报告（原写死 0）；`/match-stats`→`/snapshot-stats`；scheduler 不再 unknown |
| S5 Reports 重建 | `c1cb704` | 9 用例；version 与 SQL **33/33** 一致；docx 36744 字节；Word 文件随删除清理 |
| S6 Matching 重建 | `2d5ec3e` | snapshots 79/22/57 与 SQL 一致；legacy 4 路径 404；**admin 501 归零** |

### 过程中的坑（续 S0 记录，供后续步骤参考）

1. 沙箱禁止创建子进程 → `vite build` 必失败（`spawn EPERM`）；构建/线上验证须走 Docker 或正常 shell。
2. Docker named volume 只在**首次为空**时从镜像拷贝 → 改前端后必须显式刷卷（`docker run --rm -v <vol>:/target <img> sh -c "cp -a /app/dist/. /target/"`）。
3. **admin 可以删除自己** → 删完自身 token 立即失效（S2/S5 的清理脚本各撞一次）。建议后续加保护。
4. `AdaptiveScheduler` 无公开 `running` 属性（只有 `_scheduler.running`）→ S4 前 `/system-health` 恒 unknown。
5. `ReportRecord.version` 是抛 `NotImplementedError` 的 property → 禁用 `model_validate`，S5 走相关子查询。
6. 仓库根 `.env` 含 `Settings` 未声明键 → 从根目录调 `get_settings()` 会 `extra_forbidden`；`seed_admin.py` 用 `chdir(backend/)` 规避。

### 待办（尚未完成）

- **S7** 子计划已写：`docs/superpowers/plans/2026-09-20-admin-s7-import-pipeline.md`，待拍板 7 个决策点。
- **前端最后一步 B**：`docker compose up -d --build admin-frontend` + 刷卷 + `docker compose restart nginx`（线上仍是 S0 之前的 bundle）。
- 学生端同类 event-loop 测试问题（`test_journey_status` / `test_matching_new` / `test_report_records` / `test_resume_api`）。
- 管理端自删保护；学生端 `/career` 前端路由与无人引用的 `src/api/career.ts` 归学生端计划清理。
