# S7 子计划：导入模块接真实 import_pipeline（B 尾部）

> **日期**：2026-09-20
> **父计划**：`docs/superpowers/plans/2026-09-20-admin-console.md`（§4 S7）
> **BASE**：S6 commit 之后（S6 待用户审查通过）
> **状态**：**待用户拍板 §2 的 6 个决策点**，拍板后才开工
> **执行方式**：沿用父计划 D5（每步实现 → 出证据 → 等审查 → 精确 commit）

---

## 1. 现状与实测事实

### 1.1 当前实现（`backend/app/api/v1/admin/import_module.py`）

| 端点 | 现状 | 问题 |
|---|---|---|
| `POST /upload` | 存盘 `uploads/import/<uuid4>_<safe_name>` + 建 `DataImportJob(status=pending)` | **落盘路径没记进 DB**（`DataImportJob` 无 `file_path` 列）→ 后续无法定位文件 |
| `POST /{id}/process` | 把 status 置 `processing` 后 `asyncio.create_task(_process_import)` | **未 commit 就起任务**（竞态）；重启即丢任务 |
| `_process_import` | `for i in range(100)` 造 **100 条假岗位** 写 `job_raw_data` | **完全是假的**；且结束时只 `flush` 不 `commit`（状态可能不落库） |
| `GET /{id}/stream` (SSE) | `while True: await db.refresh(job)` | **复用请求级 session** 长期占用连接 |
| `GET /progress`、`GET ""`、`GET /{id}` | 正常 | 契约可复用 |

### 1.2 真实流水线（`backend/app/core/job_agent/graphs/import_pipeline.py`）

```
load_data → clean_data → dedup → quality_judge → extract → portrait → END
（6 节点 LangGraph，compile_import_pipeline() 得到可编译图）
```
- 入参：`{"file_path": str, "sheet_name": 0, "nrows": int | None}`
- 出参（state）：`total_input` / `total_passed` / `total_rejected` / `total_exported` / `portrait_rows` / `rejected_rows` / `status` / `error_message`
- **⚠️ 流水线不落库**：`node_portrait` 只把 `portrait_rows` 放回 state，没有任何 DB 写入节点
- **⚠️ 无进度回调**：但可用 `graph.astream()` 逐节点产出 → 可做**阶段级**进度（6 档），拿不到行级进度
- **⚠️ 成本**：`quality_judge` + `extract` + `portrait` 每行各 1 次 LLM → **3 次/行**；100 行 = 300 次调用
- 数据读取（`tools/data_loader.py`）只支持 **xlsx/xls**（openpyxl/xlrd + pandas），**不支持 CSV**

### 1.3 可复用的落库工具（`app/core/job_agent/tools/db_writer.py`）

- `_write_raw_data(data)` → 写 `job_raw_data`
- `_write_profile(data)` → 写/更新 `job_profiles`，**以 `title` 为去重键**（命中则 update）
- 二者自带 `async_session_factory` 独立 session（无需传入请求 session）
- `JobProfile` 字段与 `_write_profile` 的构造一致，另有 `source_data_ids` (JSONB) 可用于**批次追溯/回滚**

### 1.4 前端期望（`frontend/admin/src/views/Import.vue`）

轮询 `GET /{id}/progress`，读 `progress_pct` / `status` / `processed_rows` / `total_rows` / `success_count` / `error_count`；`status ∈ {pending, processing, completed, failed}`。**S7 不改变该契约**。

### 1.5 环境事实

- `uploads/import/` 现有 **66 个历史测试文件**（`*_test.csv`、`*_process_test.csv`），是该目录的历史垃圾（`uploads/` 已 gitignore，不影响提交）
- `backend/app/api/v1/admin/import_module.py` **是他人 in-progress 的 dirty 文件**（`uuid4` 文件名修复）→ S7 必然要改它，**需先确认归属**

---

## 2. 待用户拍板的 6 个决策点

| # | 问题 | 选项 | 我的建议 |
|---|---|---|---|
| **D-S7-1** | 文件路径怎么传？ | **A**：先建 job 行 → 文件命名为 `<job_id>_<safe_name>` → 处理时按 `uploads/import/{job_id}_*` 定位（**无 schema 变更**）<br>**B**：给 `DataImportJob` 加 `file_path` 列（需 DDL/迁移，触发"数据库设计决策必须先问用户"铁律） | **A**（改动小、无迁移；且顺便修掉"路径没记录"的缺陷） |
| **D-S7-2** | 上传允许 `.csv` 但流水线只读 xlsx/xls | **A**：给 `data_loader` 加 CSV 分支（pandas `read_csv`）<br>**B**：把 `.csv` 从 `ALLOWED_EXTENSIONS` 移除 | **A**（上传入口已承诺支持 CSV，砍掉是功能倒退） |
| **D-S7-3** | 单次导入行数上限 | **A**：默认 `nrows=50`，可用环境变量 `IMPORT_MAX_ROWS` 覆盖<br>**B**：不限（按文件全量） | **A**（3 次 LLM/行，100 行=300 次调用；防止误点一次烧光额度） |
| **D-S7-4** | 落库范围 | **A**：只写 `job_profiles`（`portrait_rows`，title 去重 upsert）<br>**B**：A + 把原始行也写 `job_raw_data`（便于回溯）<br>**C**：只写 raw，不写 profile | **B**（原始数据可追溯；`source_data_ids` 里带 `import_job_id` 便于**按批次回滚**） |
| **D-S7-5** | 进度口径 | **A**：`graph.astream()` 按 6 阶段映射百分比（0/16/33/50/66/83/100）<br>**B**：只有 0 → 100（跑完才变） | **A**（前端已有进度条，体验差别大） |
| **D-S7-6** | 行级失败策略 | **A**：任一行 LLM 失败 → 整单 `failed`，`errors` 记录失败行与原因<br>**B**：跳过失败行继续，最后汇总 | **A**（首版宁可整单失败，避免"部分成功"的账算不清；errors 会给出具体行） |
| **D-S7-7** | 他人 dirty 的 `import_module.py` 怎么办？ | **A**：S7 直接在其之上改（其 `uuid4` 命名会被 `<job_id>_` 方案取代）<br>**B**：先让别人提交/还原，再开工 | 需要你确认该改动归属；若无主，**A** |

---

## 3. 步骤拆解（每步一次审查 + 一次 commit）

### S7-1 文件定位 + 状态机（**不接流水线、不依赖 LLM**）

**改动**：`backend/app/api/v1/admin/import_module.py`

- `upload`：改为「**先建 job 行并 commit 拿到 id** → 用 `<job_id>_<safe_name>` 落盘 → 回写 `file_size`」；返回 job
- `process`：**先 commit** `status="processing"` + 清零计数，**再** `asyncio.create_task(_process_import(job_id))`
- `_process_import`：**删掉 100 条假数据循环**；改为「按 `uploads/import/{job_id}_*` 定位文件 → 用 `data_loader` 读真实行数 → 写 `total_rows` → `status="completed"`」（本步**不跑** 6 阶段、**不落库**）
- 文件定位失败 → `status="failed"` + `errors=["未找到上传文件 ..."]`
- SSE：改为**每轮新开短 session**（`async_session_factory`）读取，不再复用请求 session

**验收（全自动）**
1. pytest：`upload → 落盘文件名以 job id 开头`；`process → status=processing 已落库`；`poll → completed 且 total_rows == 真实行数`；`不存在 job → 404`
2. 活体：造一个 3 行 CSV/xlsx → upload → process → 终态 `completed`，`total_rows=3`，且 **`job_profiles` 条数不变**（证明没造假数据）
3. 反例：job 对应的文件被删 → `failed` 且 `errors` 有内容

### S7-2 CSV 支持（若 D-S7-2 选 A）

**改动**：`backend/app/core/job_agent/tools/data_loader.py`（加 `_load_csv_sync` + 扩展 `_detect_engine`/入口分支）
**验收**：单测（CSV 含中文字段 → 列映射正确）；活体：CSV 走 `load_data` 节点返回 `total == 行数`

### S7-3 接流水线 + 阶段级进度（LLM 全部 mock 可测）

**改动**：`import_module.py`（改 `_process_import`）、必要时新增 `backend/app/api/v1/admin/_import_runner.py`
**要点**
- `graph = compile_import_pipeline()`；`async for chunk in graph.astream({"file_path": path, "nrows": IMPORT_MAX_ROWS})` → 每阶段更新 `status`/`processed_rows`（映射见 D-S7-5）
- 计数映射：`total_input → total_rows`、`total_passed → success_count`、`total_rejected → error_count`
- `rejected_rows` 的 grade/原因写入 `errors`（截断，避免爆 JSONB）
- 任一异常 → `status="failed"`、`errors=[str(exc)]`、`error_count=total_rows-processed`
**验收**：pytest（`unittest.mock.patch` 掉 4 个工具的 `ainvoke`，手法同 `tests/test_core/test_job_agent_import_pipeline.py`）断言：状态机阶段推进、计数映射、异常路径；`pytest -k admin` 不回归

### S7-4 落库（job_profiles / job_raw_data，按 D-S7-4）

**改动**：`_import_runner.py`
- 复用 `db_writer._write_profile`（title 去重 upsert）/ `_write_raw_data`
- 写完后把 `success_count` 修正为**实际落库条数**；`source_data_ids={"import_job_id": id, "raw_ids": [...]}`
- 提供**按批次回滚**：`job_profiles.source_data_ids->>'import_job_id' = <id>` 可定位该批；S7-6 可加一个管理端点或脚本
**验收**：活体 2 行小样本 → `job_profiles` 增 2；再导同一文件 → **不新增**（命中 title 去重，走 update）

### S7-5 失败/恢复 + 上限

**改动**：`_import_runner.py`、`import_module.py`、`app/config.py`（`import_max_rows: int = 50`）
- 上限：`nrows = settings.import_max_rows`（可被 `IMPORT_MAX_ROWS` 覆盖）
- 启动恢复：`main.py` startup 里把 `status="processing"` 的 job 标记为 `failed`（+`errors=["服务重启，任务中断"]`）
**验收**：单测（模拟启动恢复）；活体（改一行代码触发异常 → 状态 failed 且 errors 有内容）

### S7-6 前端联调 + 收尾

**改动**：`frontend/admin/src/views/Import.vue`（展示 `errors` 摘要 / 阶段文案）、清理 `uploads/import` 66 个历史测试文件（可选，`uploads/` 是 gitignored）
**验收**：档1（vue-tsc 0 + build）、档2（你在页面看进度条真实推进到 100%，失败时能看到原因）

---

## 4. 风险与回滚

| 风险 | 应对 |
|---|---|
| LLM 额度/费用（3 次/行） | D-S7-3 行数上限；先跑 2 行小样本；失败即整单 failed（D-S7-6A） |
| LLM key 不可用（当前日志已见 402 配额不足） | 首版允许"整单 failed + errors 明确"，前端展示原因；不静默吞 |
| `job_profiles` 被测试数据污染 | `source_data_ids.import_job_id` 支持按批次定位删除；活体测试只用 2 行并在验收后清理 |
| 后台任务丢失（进程重启） | S7-5 启动恢复：stale `processing` → `failed` |
| 与既有 dirty 改动冲突 | D-S7-7 先确认归属；只 stage 本步文件，绝不 `git add -A` |

---

## 5. 不动清单（沿用父计划 §5）

- `backend/app/api/v1/auth.py`、`users.py`、`chat.py`、`core/agent/nodes.py`、`docker-compose.yml`（他人 dirty）
- `frontend/student/**`（含 untracked `src/api/career.ts`）
- 明确**要改**的例外：`backend/app/api/v1/admin/import_module.py`（S7-1 起）——**需先按 D-S7-7 确认归属**

---

## 6. 开工前置

1. 用户拍板 §2 的 6 个决策点（D-S7-1 ~ D-S7-6）+ 确认 D-S7-7
2. S6 已 commit（当前待审查）
3. `IMPORT_MAX_ROWS` / LLM key 状态确认（若 key 不可用，S7-3/S7-4 的活体验证退化为 **全 mock** + 1 行 dry-run）

---

## 7. 执行台账（本地记录，计划文件不 commit）

### S7-1 文件定位 + 状态机 — 状态：实现完成，等审查（未 commit）

**决策采用**：D-S7-1=A、D-S7-2=A、D-S7-3=A、D-S7-4=B、D-S7-5=A、D-S7-6=A、D-S7-7=A
（用户 2026-09-22 指示「s7 开工」，按 §2 建议集执行；S7-1 只受 D-S7-1 影响，未触碰 LLM）

| 改动文件 | 说明 |
|---|---|
| `backend/app/api/v1/admin/import_module.py` | upload 先建行取 id → `<job_id>_<safe_name>` 落盘；process 先 commit 再调度；`_process_import` 删 100 条假数据改真实行数；SSE 每轮短 session + 900s 上限；新增 `_find_upload_file` / `_schedule_process` |
| `backend/app/core/job_agent/tools/data_loader.py` | **S7-2 提前并入**：新增 `_load_csv_sync`（UTF-8-BOM → GBK 回退）+ `_load_rows_sync` 分派 |
| `backend/tests/test_api/test_admin_import.py` | +7 用例（落盘命名 / 路径穿越消毒 / 按 id 定位 / 调度前已落库 / 真实行数 / 文件缺失失败 / 不写假数据）+ 模块级 autouse「不真调度」探针 |
| `backend/tests/test_core/test_job_agent_data_loader.py` | +4 CSV 用例（中文表头映射 / GBK 回退 / nrows / 仅表头） |

**档 1 证据**

| 检查 | 结果 |
|---|---|
| `pytest tests/test_api -k admin -q` | **84 passed**（S6 后基线 77 + 本步 7），0 failed / 0 ERROR |
| `pytest tests/test_api/test_admin_import.py -q` | 14 passed |
| `pytest tests/test_core/test_job_agent_data_loader.py -q` | 14 passed（原 10 + 4） |
| `pytest tests/test_core/test_job_agent_import_pipeline.py + data_loader -q` | 26 passed |
| `ruff check`（4 个改动文件） | All checks passed |

**活体（经 nginx，真实后端 `--reload` 已生效）**

| 场景 | 结果 |
|---|---|
| 正常：3 行中文表头 CSV → upload → process → poll | job 154：`completed`，`total_rows=3 / processed=3 / success=3 / pct=100.0`（polls=2），落盘 `154_s7_live3.csv` 135B |
| 不造假数据 | `job_raw_data/job_profiles` 前后均为 **0/145** |
| 反例：删除上传文件后再 process | job 155：`failed`，`errors=["未找到上传文件：uploads/import/155_*"]` |
| SSE | 已完成 job 的流只推 1 条事件即结束（短 session 生效，不再长期占用请求 session） |

**过程中发现的坑（供 S7-3 起参考）**

1. `TestClient(app)` 未作为上下文管理器时**每请求一个临时事件循环**，请求结束即销毁 → 端点 `create_task` 调度的任务在测试里永不执行，还会变成「未取回异常」污染后续用例（实测报 `AttributeError: 'NoneType' object has no attribute 'send'`）。故本模块加 autouse 探针 + 直接 `asyncio.run(_process_import(...))` 验证主体。
2. `process` 里 `commit` 后不能省 `refresh`：`updated_at` 是库端 `onupdate` 生成列，不 refresh 会在响应序列化时懒加载 → asyncpg 下 `MissingGreenlet`。正确顺序 = **commit → refresh → 调度**。
3. `import_module` 在**模块级**绑定了 `async_session_factory`；测试里 patch `app.infrastructure.database.async_session_factory` **无效**，必须 patch `import_module.async_session_factory`，否则 runner 走池化引擎、`pool_pre_ping` 撞已关闭的 loop 连接。
4. `scripts/seed_admin.py` 的文档示例②有误：容器 WORKDIR 是 `/app`，实际要 `docker compose exec backend sh -c "cd /app/backend && python scripts/seed_admin.py ..."`。
5. 上传目录即 `backend/uploads/import/`（bind mount），宿主机可直接看到 `<job_id>_*` 文件 —— 反例测试靠删宿主机文件即可复现。

**与计划的偏差（已声明的实现选择）**

1. upload 用 `flush()` 取 id 而非 `commit()`：id 同事务可得，落盘失败与建行一起回滚，少一次提交（活体已证行可见、process 可读）。
2. S7-2（CSV 分支）并入本步：S7-1 的「真实行数」统计必须有它，否则允许上传的 `.csv` 必然 `failed`。
3. S7-1 的 `success_count` 语义 = **成功解析行数**；S7-3/S7-4 接入流水线后改写为「通过质检 / 实际落库」条数。
4. SSE 增加 900s 存活上限（顺带修掉断连后连接泄漏）。
5. 新增 `_schedule_process()` 接缝，供测试断言「调度前状态已落库」。

**测试副产物（dev 库，不影响提交）**

- 新建管理员 `s7admin`（id=1073，密码 S7admin12345）用于活体验证；不需要可删。
- `data_import_jobs` 新增 154/155 两条记录；`uploads/import/154_s7_live3.csv` 保留作证据。

---

### S7-3 接流水线 + 阶段级进度 — 状态：实现完成，等审查（未 commit）

**决策采用**：D-S7-3=A（上限 50，S7-5 提升为 settings）、D-S7-5=A（6 阶段进度）、D-S7-6=A（整单失败）、D-S7-7=A

| 改动文件 | 说明 |
|---|---|
| `backend/app/api/v1/admin/_import_runner.py` | **新增**：后台执行器。`compile_import_pipeline().astream(..., stream_mode="updates")` 逐阶段消费；`STAGE_PROGRESS` 阶段→百分比；**每阶段 commit**；计数映射 `total_input→total_rows`、`total_passed→success_count`、`total_rejected→error_count`；D 级原因写有界 `errors`（20 条 / 200 字）；异常→整单 `failed` |
| `backend/app/api/v1/admin/import_module.py` | `_process_import` 改为薄适配层（定位文件 → 交给 runner） |
| `backend/app/core/job_agent/graphs/import_pipeline.py` | **缺陷修复**：`node_load_data` 把 `load_excel_data` 的 `error` 冒泡为 `status=failed` + `error_message`（原先只取 `rows`，损坏文件被当空表跑完） |
| `backend/tests/test_api/test_admin_import.py` | +7 用例（阶段逐段落库 / payload 带上限与路径 / 计数与 D 级原因 / 异常→failed / 节点自报失败→failed / 真流水线全过 / 真流水线全 D / 坏文件→failed）；S7-1 两个 runner 用例升级为「真流水线 + mock 3 个 LLM 工具」；patch 目标改 `_import_runner.async_session_factory` |

**档 1 证据**

| 检查 | 结果 |
|---|---|
| `pytest tests/test_api -k admin -q` | **91 passed**（S7-1 后 84 + 本步 7），0 failed / 0 ERROR |
| `pytest tests/test_api/test_admin_import.py tests/test_core/test_job_agent_import_pipeline.py -q` | 33 passed |
| `ruff check`（4 个改动文件） | All checks passed |

**活体（经 nginx + 容器内真 LLM；管理员 `s7admin`）**

| 场景 | 结果 |
|---|---|
| LLM 前置探测 | 容器内 `deepseek` 正常（`LLM_OK`）。**宿主机探针会误报 402**：宿主机读 `backend/.env`（longcat-only），容器读根 `.env`（deepseek,qwen,longcat）—— 两者不同源，判断可用性必须进容器探 |
| 正常：2 行中文表头 CSV，真 LLM 质检/提取/画像 | job 220：`completed`，`total=2 / processed=2 / ok=2 / err=0`，进度快照 5 个（0 → 50 → 100，阶段推进可见） |
| 反例：64 字节垃圾 `.xlsx` | job 221：`failed`，`errors=["File is not a zip file"]`（**修复前误判 completed**） |
| 落库计数 | `job_profiles 160→160`、`job_raw_data 0→0`（Δ0，S7-3 不写库，符合范围） |

**过程中的坑（供 S7-4 起参考）**

1. 沙箱 shell 是 **Windows PowerShell 5.1**（无 `pwsh` 7）→ `Invoke-RestMethod -Form` 不可用；活体脚本改用 **Python + httpx** 最稳（中文/ multipart 都不折腾）。
2. 宿主机跑 pytest 时 `app/config.py` 的 `env_file=".env"` 按 **CWD** 解析 → 读到 `backend/.env`（longcat-only，gitignored）；`test_config.py::test_default_llm_fallback_order` 因此失败，与本步无关。
3. `tests/test_core` 另有 5 个失败来自**他人 dirty 的 `core/agent/nodes.py`**（新增 `set_agent_context()` 前置要求）。用**干净 worktree 对照实验**定位：搬入该文件即复现 5 失败，HEAD 上 44 全绿；搬入 `backend/.env` 即复现那 1 个 config 失败。
4. `graph.astream(..., stream_mode="updates")` 每节点产出一个 `{node: update}`；进度**必须每阶段 commit**，否则 `/progress` 只能看到 0 或 100。
5. `async_session_factory` 是 `expire_on_commit=False` → 阶段提交后继续改 job 属性安全，无需每阶段 `refresh`。

**与计划的偏差（已声明的实现选择）**

1. 新增 `_import_runner.py`（计划「必要时」允许）：后台主体与 HTTP 层分离，S7-4 接落库时不必再动 `import_module.py`。
2. 修了**计划未列**的 `node_load_data` 缺陷（读失败冒泡）—— 不修则损坏文件静默报成功，直接违反 D-S7-6「失败必须可见」；这是活体跑出来的，不是设计时预见的。
3. `IMPORT_MAX_ROWS=50` 暂放 runner 模块常量，S7-5 提升为 `settings.import_max_rows`。
4. S7-1 的两个 runner 用例语义升级为「真流水线 + mock LLM 工具」（否则会真调 LLM）。

**测试副产物（dev 库）**：`data_import_jobs` 新增 202/203/220/221；`uploads/import/` 下有对应文件；`backups/s73_live_check.py` 是活体脚本（`backups/` 未纳入版本控制）。


