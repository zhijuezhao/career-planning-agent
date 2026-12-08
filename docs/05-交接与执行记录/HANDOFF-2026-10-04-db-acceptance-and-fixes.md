# 交接：B1–B5 的 DB 全链路验收 + 三个真事故（2026-10-04 续）

> 承接 `docs/HANDOFF-2026-10-04-import-pipeline-b1-b5.md`（那份讲"改了什么"）。
> 这份讲"**真跑起来之后发现了什么、修了什么、还剩什么**"。只读一份就读这份。

---

## 0. 一句话状态

Docker 起来了、DDL 应用了、验收脚本跑通了（小样本 **33/33**）；**真实 524 行已导入并产出 75 条聚合画像**
（库里另有 12 条 persist 留下的骨架画像，见 §4.2）。
过程中发现并修复了：**① 1 个跨片聚合真 bug**、**② 1 个会静默毁掉 LLM 路由的测试污染（最严重）**、
③ 验收脚本自身的 8 个坑、④ B3 上线时漏改的 4 个旧用例。代码仍未 commit（见 §6）。

---

## 1. 过程（按顺序）

1. 启动 Docker Desktop（**非标准安装路径**：`C:\Users\Lenovo\AppData\Local\Programs\DockerDesktop\Docker Desktop.exe`）；
   `docker compose up -d postgres redis backend`（只起这三个，跳过前端镜像构建）。
2. `scripts/apply_ddl.py`（先 `--dry-run`）→ 真跑：`status`→32、`level` 三步置 NOT NULL + 回填、
   `salary_stats`/`aggregate_card`/`job_raw_data.payload` 三列、删旧唯一索引 `uq_job_profiles_title_key`、
   建 `uq_job_profiles_title_level`。
3. 跑验收脚本 → **24/28**，逐项定位（见 §2）。
4. 修复后小样本 **33/33**。
5. 真实文件从 `C:\Users\Lenovo\Downloads\原始比赛数据_清洗后.xlsx` 拷到
   `backend/uploads/import/`（`uploads/` 已 gitignore），跑 `--full`：
   524 行 → 11 片 → **398 行过质检 / 105 判 D**。
6. **发现聚合 75 组全失败** → 定位到 LLM 路由被测试删掉（§2.2）→ 修测试 + 恢复绑定 +
   只重跑聚合（`rerun_aggregate.py`，约 5 分钟）→ **75 组全部成功**（含 35 条「不限」+ 40 条分等级）。

---

## 2. 修了什么

### 2.1 真 bug：阶段 8 只聚合了**最后一片**的岗位（生产代码）

`_finish_slice(touched_titles=...)` 这个参数**从来没有生产调用方传参** —— 只有单测传。
于是 `stats.slices.touched_titles` 永远是 `[]`，`_run_pipeline` 里的
`titles = _touched_titles(最后一片的 passed_rows)` 就是**全部**要聚合的岗位。

实测 3 片样本：第 1 片的岗位永远拿不到 `salary_stats` / `aggregate_card`，只剩"逐行 upsert"的骨架画像
（B4 的全部价值都在综合卡里）。真实表的 11 片同理：只有第 11 片的岗位会被聚合。

**修复**（`backend/app/api/v1/admin/_import_runner.py`）：

* `_run_pipeline` 把 `_touched_titles(state["passed_rows"])` 传进 `_finish_slice` → 跨片累积；
* 结束时从 `stats.slices.touched_titles` 取并集交给阶段 8；
* `_run_aggregation(session, job, titles: set[str])` 签名收紧（原来 `| None`），并新增
  **空集合就跳过**的护栏 —— 原来空集合会被 `titles or None` 改写成 `None`，
  语义是"重算全库所有岗位"（实测全库 87 组 ≈ 174 次 LLM），一次"什么都没导进来"的操作会白烧一整轮额度。

**测试**：`tests/test_api/test_import_slice_gate.py::TestSliceAggregationWiring`
断言打在 `_run_pipeline` 上（这类错误**只在调用方**，纯函数单测永远抓不到）。
已验证"去掉修复那条测试就红"。

### 2.2 测试污染：跑一次测试会把真实 LLM 路由删掉（**最严重，静默毁数据**）

`tests/test_api/test_admin_llm_config.py` 的用例会通过管理端接口把 `default` / `job_extract` /
`job_portrait` 绑到测试模型、**再解绑**（`_bind(..., None)`）来验证"解绑后回到 env 兜底"——
解绑是**真删 `llm_routes` 里的行**。而它的 fixture 只清自己造的 `b21_*` 供应商，
**不还原真实绑定**。

后果链条（本次实测）：

1. 网关照 **DB** 配置后，未绑定的功能键**不会**回退 env 的 `LLM_DEFAULT_MODEL`
   （2026-09-25 决策②：DB 里有模型就不自动接管默认）；
2. 抽取 / 画像 / 聚合 全部拿到 `LLMGatewayError: 未配置默认模型`；
3. 而这三个工具**按设计返回"骨架值"继续跑完整单** → 导入报 `completed`：
   * 47 条画像六维全是 `{"score": 3}`、`key_skills` 空；
   * `job_raw_data.payload->'extract'` 全空；
   * **75 个聚合组 0.4 秒内全失败**（`ok=0, failed=75`）；
   * 而验收脚本当时报 43/46 —— 因为"聚合已跑"只检查了 `skipped`，没检查 `failed`。

**修复**：
* `test_admin_llm_config.py`：fixture 现在 `_snapshot_routes()` 记下真实绑定，
  退出时 `_restore_routes()` 原样还原（新绑的删掉、被解绑的补回、改了 id 的改回去）。
  **已验证**：故意把还原注释掉，单跑 `test_default_route_switches_current_model` 后
  `default` 行**确实消失**；打开还原后跑完整模块 35 passed 且 4 条绑定原样保留。
* 验收脚本新增两条守卫：**"阶段 8 聚合成功"必须 `failed == 0`**、
  **"没有静默降级"（`portrait.failed` / `persist.failed` 必须为 0）**。

> ⚠️ **给新会话**：以后遇到"某个功能键疑似没生效"，**先查 `llm_routes` 表**。
> 本机 dev 库的正确绑定是：`default` / `job_extract` / `job_portrait` / `job_quality` → model 215
> （`longcat:LongCat-2.0`，实测 524 次调用全部可用）。

### 2.3 验收脚本自身的 8 个坑（全部已修）

| # | 坑 | 修法 |
|---|---|---|
| 1 | `--base` 默认 `127.0.0.1:8000`，但容器里 uvicorn 在 **8001**（8000 没人监听） | 默认改 8001；宿主上用 8002 |
| 2 | 要验"片间暂停闸门"必须 ≥2 片，而片大小由**服务端** `IMPORT_SLICE_SIZE` 决定（与 `--rows` 无关）→ 默认 50 时 12 行只有 1 片，闸门等于没验 | 文档写明用 `IMPORT_SLICE_SIZE=4` 起后端（12 行 → 3 片） |
| 3 | `status == completed` **不代表聚合完成**（聚合是 completed 之后的收尾，实测 12 行要 40–117 秒、87 组要几分钟）→ 一到 completed 就读 stats 必然读到"还没写" | 新增 `wait_for_aggregation()` 盯 `stats.aggregate` 出现；`--agg-timeout` |
| 4 | `--full` 的 DB 断言按"验收前缀"过滤岗位名 → 真实岗位名（"APP推广"…）一个都不带前缀 → **所有 DB 断言假失败** | 作用域改成：① 原始行用**导入前的 `max(id)` 水位**；② 画像用 `stats.slices.touched_titles`（`title_key`） |
| 5 | 薪资检查 `CAST(split_part(salary,'-',1) AS INTEGER)` 撞上真实表的「面议」会直接报错中断整轮 | 子查询 + `salary ~ '^[0-9]+-'` 先过滤 |
| 6 | `--full` 跑完的 cleanup 会把**刚导入的真实数据删掉** | `--full` 改为保留数据（只回收临时管理员） |
| 7 | B2 断言把"去重"和"质检收放"混在一起 | 拆成 ① 去重阶段自报（`title_company_removed == 0`；`identity_removed` 只在样本上要求 0，真实表同一编码重复是正常的）② 端到端"通过质检的行全部落库" |
| 8 | 样本 `岗位详情` 只写一行 → LLM 判 D（实测 12 行被拒 9 行）→ 阶段 8 只凑出 1 组，**等于没验** | 岗位详情写全（职责 + 任职要求 + `<br>`）；现在 12/12 过质检 |

### 2.4 B3 上线时漏改的 4 个旧用例（`tests/test_api/test_admin_import.py`）

"上传即切片"之后，这 4 个仍按**整表模式**断言的用例变红：

* `test_runner_fails_when_upload_file_missing`（删原始上传文件已不影响切片模式）
* `test_every_stage_is_committed_before_next`（`total_rows` 被 manifest 的整表行数盖掉）
* `test_pipeline_exception_marks_job_failed`（同上）
* `test_real_pipeline_fails_on_unreadable_file`（损坏文件现在在**上传切片阶段**就被发现，`/process` 返回 400）

**修法**：抽出 `_strip_slices(job_id)` 把工单还原成整表模式（沿用文件里既有的做法）；
损坏文件另加一条用例断言"上传即被 400 拒绝、不进 processing"（比"跑完再失败"更好：不烧 LLM）。

> **为什么以前没发现**：上一份交接 §5.1 的测试清单**没有包含** `test_admin_import.py` / `test_admin_jobs.py`。

---

## 3. 真实 524 行的结果（本次交付物）

| 指标 | 值 |
|---|---|
| 上传 / 切片 | 524 行 → **11 片** × 50（尾片 24）；三层完整性校验 0 问题 |
| 逐片读满 | 逐片 `total_input` 累计 **524**（`nrows=None`，无 `IMPORT_MAX_ROWS` 二次截断） |
| 质检 | 通过 **398** / 判 D **105**（≈20%；真实表多数行缺「任职要求」，质检理由可读） |
| 落库原始行 | **398**（== 通过数，一行不丢） |
| 岗位画像 | 聚合产出 **75 条**（35 条「不限」+ 40 条分等级），**每条**都带 `aggregate_card` + `salary_stats`（包络/中位数）+ 六维 + 归一化技能；库里合计 87 条 = 75 + **12 条 persist 骨架**（见 §4.2） |
| 聚合 | 75 组、`failed=0`（修复路由后只重跑聚合，约 5 分钟） |
| 小样本端到端 | 12 行 / 3 片 → **33/33 全通过**（含闸门、幂等、静默降级守卫） |

样例（真实值，不是骨架）：

```
 C/C++  | 中级 | 8000-16000  | 5 postings  | 14 skills
 Java   | 中级 | 5000-24000  | 11 postings | 10 skills
 Java   | 初级 | 1760-30000  | 16 postings | 12 skills
```

---

## 4. 遗留与建议（**别再踩**）

1. **逐片去重看不到跨片重复**：真实表 524 行里 `岗位编码` 只有 487 个唯一值，但去重是**逐片**做的
   → 跨片重复编码会被保留。保全数据的方向是对的，但上一份交接 §6 的"524→487"基线
   **在切片模式下不成立**（本次落库是按"通过质检的 398 行"）。
2. **persist 与聚合会各写一份画像（本次已有 12 条实证垃圾）**：`node_persist` 逐行 upsert 出
   `(岗位, 不限)`，聚合再写 `(岗位, 中级/初级/高级)` → 若某岗位的行**全部**落进分等级组，
   它那条 `不限` 骨架就再也没人覆盖，永远留在库里。
   本次实测：87 条 = 75 条聚合 + **12 条骨架**（`Java` / `前端开发` / `软件测试` / `日语翻译` /
   `项目经理/主管` / `实施工程师` / `技术支持工程师` / `售后客服` / `电话客服` / `科研人员` /
   `运营助理/专员` / `测试工程师`，六维全是 `{"score": 3}`、`hard_skills.tags` 为空、无综合卡）。
   这 12 条会进人岗匹配、也会出现在学生端 → **建议删掉**（或让聚合/落库两方只由一方写）。
   ⚠️ 统计"有多少条真画像"必须用 `jsonb_typeof(aggregate_card) = 'object'`：
   `count(aggregate_card)` 会把 JSON `null` 也算进去（我第一版就报错了这个数）。
3. **`job_aggregate` 不是已注册的功能键**：`FUNCTION_KEYS` 只有
   `default / job_quality / job_extract / job_portrait / job_link_extract / resume_parse / embedding`
   → 聚合**只能靠 `default`**。建议要么注册 `job_aggregate`，要么把 `default` 绑稳。
4. 本次 `--full` 那一跑的 `payload.extract` 全空（抽取当时也在失败），
   **聚合是从 `payload.source`（原始 12 列）综合的**，所以那 75 条聚合画像本身是真的
   （另外 12 条 persist 骨架是遗留垃圾，见 §4.2）。
   若要让 `payload.extract` 也齐，需要**清库后重导一次**（约 1.5–2 小时）；本次没做，
   因为重导会在 `job_raw_data` 里产生重复原始行。
5. **4 个与本次改动无关的既有失败**（跑全量 pytest 时）：
   * `test_career_fields.py::TestBackfilledData`（2 条）：`scripts/backfill_career_fields.py` 没在这个 dev 库跑过
     （唯一的 `C/C++` 画像 `career_path` 为 NULL）；
   * `test_config.py::TestLLMSettings::test_default_llm_fallback_order`：`backend/.env` 把
     `LLM_FALLBACK_ORDER` 设成了 `longcat`，用例却断言代码默认值；
   * `test_journey_status.py`：pytest-asyncio teardown 报 `Event loop is closed`（测试基建问题）。
6. **跑全量测试会污染 dev 库**：本次跑完堆了 28 条测试画像 + 78 个测试工单，直接把
   `test_admin_dashboard` / `test_career_fields` / `test_chat_workflows` 等**数据断言用例**弄红
   （我手工清理后它们立刻恢复）。`scripts/cleanup_test_data.py` 就是为此准备的。
7. `config.py` 的 `matching_skill_weight=0.15`（混合公式）**用户已拍板保持现状**，未改。

---

## 5. 怎么复现 / 再验

```powershell
# ① 起环境（Docker Desktop 不在标准路径）
Start-Process "C:\Users\Lenovo\AppData\Local\Programs\DockerDesktop\Docker Desktop.exe"
cd "D:\code\Qoder\student job agent"; docker compose up -d postgres redis backend

# ② DDL（幂等；先 dry-run 看清单）
docker exec -e PYTHONPATH=/app/backend -w /app/backend career_backend python scripts/apply_ddl.py --dry-run
docker exec -e PYTHONPATH=/app/backend -w /app/backend career_backend python scripts/apply_ddl.py

# ③ 小样本验收（要验片间闸门 → 用 4 行一片另起一个后端）
docker exec -d career_backend sh -c "cd /app/backend && IMPORT_SLICE_SIZE=4 PYTHONPATH=/app/backend \
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8010 > /tmp/acc8010.log 2>&1"
docker exec -e PYTHONPATH=/app/backend -e PYTHONIOENCODING=utf-8 -w /app/backend career_backend `
  python scripts/acceptance_import_pipeline.py --base http://127.0.0.1:8010     # 期望 33/33

# ④ 只重跑聚合（不重烧抽取额度）
docker exec -e PYTHONPATH=/app/backend -e PYTHONIOENCODING=utf-8 -w /app/backend career_backend `
  python scripts/rerun_aggregate.py

# ⑤ 单测（本机 dev 库在跑时，这 5 个文件别一起跑，改成逐个跑更快）
cd backend
python -m pytest tests/test_api/test_import_slice_gate.py tests/test_api/test_import_runner_dedup_alert.py `
  tests/test_api/test_admin_import.py tests/test_api/test_admin_llm_config.py tests/test_core/test_job_aggregate_service.py -q
```

---

## 6. 关于 commit（建议：**一条**，不按 5 条拆）

上一份交接建议"按 B1–B5 分 5 个 commit"。**不建议**：`config.py`（B3+B4+B5）、`apply_ddl.py`（B3+B4）、
`_import_runner.py`（B3+B4）、验收脚本（全部）都跨批，文件粒度拆不干净，
hunk 级拆分会造出"中间跑不起来"的提交（例如 B3 的 `_import_runner.py` 会引用 B4 才有的
`job_aggregate_service`）。所以建议一条 commit 装下 B1–B5，消息里按 B1…B5 分节说明。

文件清单（46 个）见上一份交接 §3，外加本次新增/改动：
`backend/tests/test_api/__init__.py`、`docs/HANDOFF-2026-10-04-db-acceptance-and-fixes.md`（本文件）。
**不要**把其它工作流的改动混进来（`app/api/v1/auth.py`、`app/api/v1/users.py`、`docker-compose.yml`、
`frontend/student/**` 的删除等都不是 B1–B5）。
