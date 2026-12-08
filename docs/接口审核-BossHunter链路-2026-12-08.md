# BossHunter 自动化链路 · 接口审核报告

> 日期：2026-12-08
> 范围：管理端「自动化采集」→ 后端调度 → 宿主机 `automation_bridge.py` → BossHunter → `collect_staging` → 管线
> 审核方式：逐文件读源码（本项目 + `D:\code\BossHunter`），未运行真实采集
> 结论：**链路设计合规（无旁路写画像、BossHunter 只做数据源、管理接口全部鉴权），但有 5 个 P0 缺陷会导致联调跑不通或数据错，必须先修再联调。**

---

## 1. 接口清单

### 1.1 管理端 → 后端（REST，全部 `require_admin`）

| 方法 | 路径 | 作用 | 成功返回 | 失败返回 |
|---|---|---|---|---|
| GET | `/api/v1/admin/automation/schedules` | 列表 | 200 `{total, items[]}` | 401 |
| POST | `/api/v1/admin/automation/schedules` | 新增 | 201 对象 | 409（任何异常） |
| PATCH | `/api/v1/admin/automation/schedules/{id}` | 编辑/停用 | 200 对象 | 404 |
| DELETE | `/api/v1/admin/automation/schedules/{id}` | 停用（软删） | 204 | 404 |
| POST | `/api/v1/admin/automation/schedules/{id}/run` | 立即执行 | 202 `{task_id, status}` | 404 |
| POST | `/api/v1/admin/automation/run-due` | 手动触发到期 | `{triggered}` | — |

### 1.2 后端内部调用

| 调用 | 文件 | 说明 |
|---|---|---|
| 调度循环（每 60s） | `app/main.py` | PG advisory lock `automation_scheduler`，多 worker 只跑一份 |
| `run_due_schedules` → `run_schedule_now` | `automation_service.py` | 跳过 `source_type=bosshunter`；创建 `industry_automation` 任务并**立即置 `last_run_at`** |
| `TaskRunner.run(task_id)` | `tasks/runner.py` | 进程内 `asyncio.create_task` |
| `IndustryAutomationWorkflow` → `JobCollectWorkflow` → `get_source(adapter)` | `workflows/` | 适配器注册表只有 `shixiseng / boss / zhaopin` |
| `approve_staging` → `run_rows_pipeline(raw_only=True)` → `aggregate_roles(min_postings=10)` | `collect_service.py` | 画像唯一入口 |

### 1.3 宿主机 bridge → BossHunter（`http://127.0.0.1:8686`）

| 方法 | 路径 | 用途 | 对端限制 |
|---|---|---|---|
| GET | `/api/agent/state` | 轮询任务状态（10s 一次，最长 900s） | 仅 loopback 对端 + Host 必须是 localhost/127.0.0.1 + Origin 同源，否则 403 |
| POST | `/api/agent/tasks` `{mode:"collect", confirm:true}` | 触发采集 | 启动前检查失败 400；已有任务 409 |
| GET | `/api/agent/evaluations/pending?limit≤10` | 仅当 SQLite 文件不存在时的降级读取 | 字段裁剪版（无 url） |

### 1.4 bridge → 本地存储

| 目标 | 操作 |
|---|---|
| `D:\code\BossHunter\data\bosshunter.db`（SQLite） | 只读 `SELECT * FROM jobs WHERE status='pending' AND deleted_at IS NULL ORDER BY created_at DESC LIMIT 200` |
| PostgreSQL `job_update_schedules` | 读到期配置；写 `last_run_at` |
| PostgreSQL `agent_tasks` / `collect_staging` | 建 `job_collect` 任务；写 staged/rejected 行 |
| 管线 | `approve_staging` → 清洗/去重/规则质检/LLM 抽取 → `job_raw_data` → 聚合 |

---

## 2. 数据传输流程（逐步结构与边界）

```text
① 管理端新增调度
   入参：source_key(≤200,唯一) source_name(≤200) source_type(自由字符串≤50)
        industry(自由字符串≤100) keywords(≤300) interval_days(0.1~365) is_active
   边界：有长度/范围限制；❌ source_type / industry 没有枚举校验
② 后端调度每 60s 扫描
   规则：is_active 且 last_run_at 为空或超过 interval_days
   边界：❌ last_run_at 为空的调度在服务启动 15s 后立刻触发；bosshunter 类型被跳过，交给 bridge
③ bridge 每 60s 扫描（宿主机）
   规则：同②，但只取 bosshunter 类型
   边界：❌ 多条到期只触发一次采集，全部记到 due[0].industry；❌ keywords 不传给 BossHunter
④ POST /api/agent/tasks 触发采集
   边界：BossHunter 自身做启动前检查（登录态/Chrome）；❌ 失败响应体被丢弃，只记状态码
⑤ GET /api/agent/state 等待
   终态：completed / failed / stopped；❌ 超时 900s 的返回值被忽略，直接进入导入
⑥ 读 SQLite → map_item → 写 collect_staging
   门禁：标题必须是计算机岗位；域名白名单；URL 全表去重
   边界：❌ 始终读最新 200 条 pending，已导入的不会从 BossHunter 标记 → 积压≥200 后新岗位永远进不来
   边界：❌ source_domain / URL 兜底写死 zhipin.com，智联岗位会被标成 BOSS
   边界：❌ 无 url 且无 id 时 source_url 落成 "http://127.0.0.1:8686"，同任务重复 → 唯一约束炸掉整批
⑦ approve_staging → 管线 → 聚合
   边界：管线任何异常 → 行标 rejected/pipeline_failed（终态，无法再次审批）❌ 瞬时故障会把好数据永久拒绝
⑧ 写 last_run_at，commit
   边界：❌ 若⑥⑦抛异常则不 commit → 60s 后重新触发真实采集，无限循环
```

---

## 3. 安全边界（合规项）

| 项 | 结论 |
|---|---|
| 管理接口鉴权 | ✅ 6 个接口全部 `require_admin` |
| BossHunter Agent API 访问面 | ✅ 对端 loopback + Host 校验 + Origin 同源，容器内访问 403 是预期行为；bridge 用 `127.0.0.1` 可通过 |
| BossHunter 权限最小化 | ✅ Agent API 只允许 `collect / monitor / full`，不能单独跳过确认发送；bridge 只用 `collect` |
| 不旁路写画像 | ✅ bridge 只写 `collect_staging`，画像只能经 `approve_staging → aggregate_roles(≥10)` |
| 域名白名单 | ✅ 默认含 `zhipin.com / zhaopin.com / shixiseng.com` |
| 登录态存储 | ✅ 直连适配器的 cookie 只读环境变量，不落库不写日志 |
| 多 worker 重复调度 | ✅ advisory lock，专用连接，`finally` 释放 |
| Chrome 调试口 9222 | ⚠️ 默认只绑 127.0.0.1，但本机任意进程都能操控已登录的 BOSS 账号。仅限开发机，不可对外暴露 |
| HR 姓名存 raw_payload | ⚠️ `hr_name / hr_title / hr_active` 进了 JSONB。属公开信息，但建议只留做溯源，不进画像文本 |
| 错误信息外泄 | ❌ `create_schedule` 把任意异常 `str(exc)` 作为 409 返回，可能带出 SQL/约束细节 |
| 数据库账号 | ⚠️ bridge 在宿主机用 `backend/.env` 的 postgres 超级用户直连，开发期可接受 |

---

## 4. 异常与网络检查现状

| 检查点 | 现状 | 判定 |
|---|---|---|
| bridge 启动前检查 8686 是否可达 | 无；直接查库 → 触发失败只 warning | ❌ |
| bridge 检查 9222 Chrome | 无 | ❌ |
| bridge 检查 PG 可达 | 靠异常冒泡，每 60s 重试一次 | ⚠️ 可接受 |
| BossHunter 触发失败 | 只写 loguru 日志；**不建任务、不写 staging，管理端完全看不到** | ❌ 与进度报告"失败会留在任务/汇报中"不符 |
| 等待超时 | 忽略返回值，继续导入已有数据 | ⚠️ 行为合理但无记录 |
| SQLite 文件缺失 | 降级走 HTTP，最多 10 条且无 url | ⚠️ 静默降级，应告警 |
| 行业 code 不存在 | `ValueError` 冒泡 → 触发 P0-2 死循环 | ❌ |
| 管线失败 | 整批 `rejected/pipeline_failed`，不可重试 | ❌ |
| 调度循环异常 | 捕获后 60s 重试，不拖垮 API | ✅ |
| 调度循环关闭 | shutdown 时 cancel | ✅ |
| 单元测试 | bridge / import_bosshunter / automation_service **均无测试**；2468 passed 不覆盖这条链 | ❌ |

---

## 5. 缺陷清单（按严重度）

### P0 —— 不修不能联调

| # | 缺陷 | 位置 | 后果 | 修法 |
|---|---|---|---|---|
| P0-1 | 启动脚本用 `Get-Command python` 找解释器，本机 PATH 上没有 `python`（只有 `py` / `uv` / `conda`） | `scripts/dev/start-dev.ps1:203` | **bridge 根本不会被启动**，日志只有一行 warn | 显式解析解释器（backend venv → `py -3` → `uv run`），启动后做一次 import 自检 |
| P0-2 | 触发采集后若导入/管线抛异常，`last_run_at` 不落库 | `automation_bridge.py:78-87` | 每 60s 重新触发一次真实浏览器采集，无限循环 | 触发前先写 `last_run_at`（独立短事务并 commit）；失败写 `last_error` 并退避 |
| P0-3 | 对 bosshunter 调度点「立即跑」会创建后端任务 | `automation_service.py:101-112` | `get_source("bosshunter")` 抛"未知采集源"，任务失败；同时重置 `last_run_at`，bridge 的到期判断被推迟一个周期 | bosshunter 类型不建后端任务，改为写 `run_requested_at` 由 bridge 消费；或直接返回 400 说明"由宿主机 bridge 执行" |
| P0-4 | 导入永远取最新 200 条 pending，且不回写 BossHunter | `import_bosshunter.py:115-119` | 积压 ≥200 后新岗位全部被去重跳过，永远进不来 | 按上次导入水位（`created_at >`）筛选，或记录已导入的 BossHunter id |
| P0-5 | `source_domain` 与 URL 兜底写死 `www.zhipin.com` | `import_bosshunter.py:39,71-73` | 智联岗位被标成 BOSS 来源，URL 伪造 | 按 `jobs.platform / source_platform` 映射域名和 URL 模板 |

### P1 —— 联调会踩坑

| # | 缺陷 | 位置 | 修法 |
|---|---|---|---|
| P1-1 | BossHunter 触发失败（未登录/验证码/前检查不过）不产生任何任务记录 | `automation_bridge.py:68-77` | 建一条 `status=failed` 的 `job_collect` 任务，summary 写 BossHunter 返回的 `messages` |
| P1-2 | 管线瞬时异常把行标成终态 `rejected` | `collect_service.py:109-115` | 新增可重试状态（如 `pipeline_error`），允许再次 `approve_staging` |
| P1-3 | `source_type` 自由字符串；`industry` 不校验是否在 `industry_taxonomy`；`keywords` 对 bosshunter 无效（BossHunter 用自己的 config） | `schemas/automation.py`、`AutomationSettings.vue` | `source_type` 改枚举；`industry` 查表校验；bosshunter 时隐藏/禁用 keywords 并提示 |
| P1-4 | 新增调度把任意异常文本当 409 返回 | `api/v1/admin/automation.py:49-51` | `IntegrityError → 409`，其余 500 通用文案 |
| P1-5 | 无 url 且无 id 时 source_url 兜底为 bridge 自身地址 | `import_bosshunter.py:71-73` | 该行直接 `rejected / missing_url`，不写占位 URL |
| P1-6 | 多条 bosshunter 调度同时到期，只触发一次且行业全记 `due[0]` | `automation_bridge.py:60-84` | 要么只允许一条启用的 bosshunter 调度，要么按调度逐条触发并分别导入 |

### P2 —— 可以后补

| # | 缺点 | 修法 |
|---|---|---|
| P2-1 | session 在等待采集期间（最长 900s）持有空闲事务连接 | 拆成短事务：读到期的→关；等待；导入→新 session |
| P2-2 | 触发失败不记录响应体 | 记录 `resp.text[:500]` |
| P2-3 | 等待超时无记录 | 超时时在任务 summary 写 `warnings` |
| P2-4 | 导入任务状态 `awaiting_review` 但 bridge 随即自动审批；`finished_at` 早于管线 | 审批后统一改为 `completed`，管线结束再写 `finished_at` |
| P2-5 | 每次 import 把全表 `source_url` 读进内存 | 改为按本批 URL `IN` 查询 |
| P2-6 | `archive` 后 `source_key` 仍占用；PATCH 无法把字段清空 | 软删时追加时间戳后缀，或允许 `null` 显式清空 |
| P2-7 | 服务一启动，所有 `last_run_at` 为空的调度立即触发 | 新建调度默认 `last_run_at=now`，由管理员点「立即跑」开始 |
| P2-8 | bridge / import / automation 零测试 | 至少补：map_item 平台映射、到期判断、失败不更新水位、`missing_url` 拒绝 |
| P2-9 | HR 姓名进 raw_payload | 保留用于溯源，聚合时剔除 |

---

## 6. 联调前检查表

联调前必须全部为 ✅：

- [ ] P0-1 ~ P0-5 已修并通过单测
- [ ] `start-dev.bat` 双击后 `logs/automation-bridge.log` 出现启动成功，而非 "python not found"
- [ ] BossHunter 8686 监听；Chrome 9222 监听；独立 Chrome 内已登录 BOSS
- [ ] 管理端只有 **一条** 启用的 bosshunter 调度，industry 为存在的行业 code
- [ ] 预先确认 `backend/.env` 的 `DATABASE_URL` 指向 `localhost:5432`，宿主机可直连
- [ ] 先用 `python scripts/import_bosshunter.py --dry-run` 看 SQLite 里有多少 pending
- [ ] 联调用 `interval_days` 较大的值（如 30），避免 P0-2 场景下反复触发

联调验收点：

1. 触发后 BossHunter 8686 页面出现 collect 任务；
2. 任务结束后 `agent_tasks` 新增一条 `job_collect(adapter=bosshunter)`；
3. `collect_staging` 出现本任务的 staged/rejected，`source_domain` 与平台一致；
4. staged 行在管线后变为 accepted，`job_raw_data` 增加；
5. 同一岗位第二次运行不会重复入库，新岗位能进来；
6. 断开 Chrome 登录态再跑，管理端任务中心能看到失败原因。

---

## 7. 审核依据（文件）

本项目：

- `backend/scripts/automation_bridge.py`
- `backend/scripts/import_bosshunter.py`
- `backend/app/domain/services/automation_service.py`
- `backend/app/api/v1/admin/automation.py`
- `backend/app/schemas/automation.py`
- `backend/app/core/job_agent/workflows/industry_automation.py`
- `backend/app/domain/services/collect_service.py`
- `backend/app/utils/advisory_lock.py`
- `backend/app/main.py`
- `scripts/dev/start-dev.ps1`

BossHunter：

- `src/bosshunter/web/server.py`（loopback 校验、`/api/agent/*`）
- `src/bosshunter/web/tasks.py`（任务状态机）
- `src/bosshunter/db.py`（`jobs` 表结构）
