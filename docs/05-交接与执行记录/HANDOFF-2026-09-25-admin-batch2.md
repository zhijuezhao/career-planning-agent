# 接续总结：学生就业/职业规划智能体 — 管理端批 2（截至 2026-09-25）

> 用途：**新窗口续做**。本文件是本次会话（B2-0 → B2-5）的完整交接。
> 主计划文件：`docs/superpowers/plans/2026-09-23-admin-batch2-link-enrich.md`（已入库，§0 状态 / §2.4–2.7 验收 / §7 DDL 方案 / §8 步骤拆分）。

---

## 一、任务进度在哪读（优先级）

| 优先级 | 位置 | 内容 |
|---|---|---|
| ① | `docs/superpowers/plans/2026-09-23-admin-batch2-link-enrich.md` | 🧭 接续指引 + §0 状态表 + §2.4 验收基线 + §2.5 导入落库 + §2.6 AI 解析公司 + **§2.7 岗位↔公司多对多** + §7 DDL 方案 A + §8 步骤拆分 |
| ② | `git log --oneline -8` | 每个 commit 对应一步交付（见下） |
| ③ | 本文件 | 本次会话的坑、环境、待拍板事项（在主计划里没有的） |
| ④ | `docs/superpowers/plans/2026-09-20-admin-console.md`、`2026-09-20-admin-s7-import-pipeline.md` | 批 1/S7 的父计划与台账 —— ⚠️ **未提交**，只在本地工作区 |

**新窗口开场白模板**：

```
读 docs/HANDOFF-2026-09-25-admin-batch2.md 与 docs/superpowers/plans/2026-09-23-admin-batch2-link-enrich.md
的「🧭 接续指引」+ §2.7 + §8，从 B2-4（用户字段）开始继续开发。
遵守 D5（实现→档 1 证据→等「过」→精确 git add→一次 commit）/ D6 不动清单，严禁 git add -A。
```

---

## 二、项目与运行环境

| 项 | 值 |
|---|---|
| 路径 | `D:\code\Qoder\student job agent` |
| 分支 / HEAD | `master` / **`1a0bf01`** |
| 栈 | FastAPI + LangGraph + Vue3(Element Plus) × 2 前端 + nginx + postgres(pgvector) + redis |
| 管理端 | http://localhost/admin/ （nginx 80）；学生端 http://localhost/ |
| 管理员（dev） | `s7admin` / `S7admin12345` |
| 后端容器 | `career_backend`：bind mount + `--reload` → **改 Python 即时生效，不用重建**（本会话改后端全靠它） |
| Docker Desktop | 可执行文件：`C:\Users\Lenovo\AppData\Local\Programs\DockerDesktop\Docker Desktop.exe`（本会话它自己停了 3 次，需手动重启；容器随后自动起） |
| DDL | 唯一执行路径 `python backend/scripts/apply_ddl.py`（幂等；**库里没有 alembic_version 表**，别跑 `alembic upgrade`） |

---

## 三、本次会话已交付（全部入库 + 部署）

| commit | 交付 |
|---|---|
| `421d085` | **B2-0** 幂等 DDL 脚本 `backend/scripts/apply_ddl.py` + alembic migration（方案 A） |
| `05f0e31` | **B2-1** 模型配置中心：`llm_providers/llm_models/llm_routes` + 热生效 + 连通性测试 + `/admin/system` 三块页 |
| `6743df4` | **B4-1** 简历解析（`resume_parse` 功能键 + env 回退）+ embedding 接入配置中心 + 向量维度兜底 |
| `c2ce2f9` | **B2-2** 公司实体 `companies` + **导入真实落库（新增第 7 阶段 `persist`，即原 S7-4）** + 公司导航页 |
| `b5028bc` | **fix**：落库时表格空单元格不再抹掉 AI 解析出的公司字段（`_overlay_non_empty`） |
| `20cd35f` | **B2-3** 匹配明细 `job_match_records` + 学生端 `/matching/run` 落库 + 管理端「匹配明细」页 |
| `8144bb7` | **B2-5** 岗位↔公司多对多 `job_company_links` + 双向聚合查询 + 岗位页「在招公司」 |
| `b5028bc`/`0a5fb92`/`99776a7`/`84e8c65`/`1a0bf01` | docs：计划文件进度快照与每步交付记录 |

**本会话修掉的真 bug（都已在计划 §2.4 记账）**
1. `frontend/admin` 缺 `.dockerignore` → `COPY . .` 把宿主机 Windows `node_modules` 覆盖进容器，vite/rolldown 原生绑定错位，**容器构建直接失败**（已加 `.dockerignore`）。
2. `JobProfileResponse.hard_skills/soft_skills` 只收 `dict`，而提取器产出 `list` → 一条数据让整个岗位列表 500（已放宽为 `dict | list | None`）。
3. 功能路由页曾照抄 env 文案说默认模型（实际网关已用 DB 模型）→ 改为按运行时快照显示。
4. 向量维度错配要到 pgvector 写入才炸 → embedding 出口统一 `DimCheckedEmbeddings` 校验。
5. **导入落库时空单元格抹掉 AI 解析的公司** → `_overlay_non_empty`（B2-2 修订）。
6. **同岗多公司时 `job_profiles.company_id` 被后者覆盖、旧公司 `job_count` 变陈旧** → `job_company_links`（B2-5）。

---

## 四、下一步（按 §8 顺序）

| 编号 | 内容 | 依赖 | 验收要点 |
|---|---|---|---|
| **B2-4** | **用户字段**：`users.qq`/`wechat`（列已在 B2-0 建好）+ 角色白名单 + 用户管理改造 | B2-0 | 改状态/编辑/删除可用；qq/wechat 可读写 |
| **B3-1** | Link Enrich v1（零 LLM）：URL 发现 + HTTP/JSON-LD/正文提取 + 确定性合并落库 | **需批准 `lxml` + `trafilatura`** | 真实 JD 链接可补齐字段；`stats` 可见 |
| **B3-2** | Link Enrich v2（LLM + XPath）：候选 XPath + 模板缓存 + 预算闸门 + 冲突批量裁决 | B2-1、B3-1；需 `playwright`（≈150MB，默认关） | 同域第 2 行 0 调用；超预算降级 partial |
| **B3-3** | 导入页/详情展示 enrich 统计（模板命中/LLM 调用/token/预算截断） | B3-2 | 页面可见每单 token 消耗 |

**仍待用户拍板 3 项**
1. **B3-1 依赖**：`lxml` + `trafilatura` 批不批（不批则 B3-1 退化为正则 + 已有 bs4，覆盖面变小）。
2. **默认接管语义**：现状 DB 有可用 chat 模型即接管默认（未绑 `default` 路由时取第一个模型）。
3. **岗位去重粒度**（可选）：现状「一个岗位名 = 一条画像 + 多公司在招」；备选「每家公司各占一条岗位记录」（改去重键为 `(岗位名, 公司)`）。

---

## 五、纪律与操作要点（务必遵守）

**每步流程**：实现 → 出「档 1 证据」→ 等用户说「过」→ **精确 `git add` 指定文件**（严禁 `git add -A`）→ 一次 commit →（必要时）一个 docs commit → 再进下一步。

**不动清单**（他人 in-progress，不许改不许 stage）：`backend/app/api/v1/auth.py`、`api/v1/users.py`、`api/v1/chat.py`、`core/agent/nodes.py`、`docker-compose.yml`、`frontend/student/**`、`alembic/versions/c7d9e1f2a3b4_*.py`、`backups/`、`frontend/admin/tsconfig.tsbuildinfo`（构建产物，永远别 stage）。

**工作区里有一批不属于本任务的改动**（不要动、不要 stage）：18 处 `D`（`frontend/admin/preview/*`、`frontend/layout-previews/*`、`frontend/student/src/views/{chat,home,jobs,matching,profile,report,resume}/*`、`api/resume.ts`）+ 若干 `M`/`??`。其中学生端是**已完成的重构**（router 15 个目标全部存在；实测 `vue-tsc -b` + `vite build` 均 EXIT 0）。

**运维要点**
- 前端部署三步：`docker compose build admin-frontend` → 刷卷 `docker run --rm -v studentjobagent_admin_frontend_dist:/target <img> sh -c "rm -rf /target/* && cp -a /app/dist/. /target/"` → `docker compose restart nginx`
- 线上资产巡检**必须用卷内文件名**（本地/容器 hash 不同）：`docker run --rm -v <vol>:/target <img> sh -c "ls /target/assets"`，再逐个 GET `http://localhost/admin/assets/<name>` 断言 200 + `application/javascript`（用错名字时 nginx 会用 index.html 兜底返回 200 + 692 字节 + text/html，伪装成空白页）
- 本地构建：`cd frontend/admin && npx vue-tsc -b && npx vite build`；⚠️ 受限沙箱下 `vite build` 会 `spawn EPERM`（Vite 内部 `exec("net use")`）→ 需放宽沙箱；`--configLoader native/runner` 走不通（配置用了 `require`/`__dirname`）
- 容器内跑 python 要带工作目录：`docker exec -w /app/backend career_backend python -c "..."`
- 中文输出：脚本前加 `$env:PYTHONIOENCODING="utf-8"`；PowerShell 控制台显示的中文乱码**不是文件坏了**，文件用 read/grep 工具读
- 本机是 PowerShell 5.1：**没有 `Invoke-RestMethod -Form`**，多部分上传用 `curl.exe -s -X POST ... -F "file=@path;type=text/csv"`
- 临时脚本放 `.dsh-tmp/`，**提交前删掉**
- 改前端源文件、`node_modules` 相关：容器构建依赖新加的 `frontend/admin/.dockerignore`（排除 node_modules/dist），别删

---

## 六、当前测试基线（判断是否回归）

| 套件 | 结果 |
|---|---|
| `pytest tests/test_api -k admin -q`（在 `backend/` 下跑） | **168 passed / 0 ERROR** ← 必须守住 |
| `pytest tests/test_core -q` | **429 passed / 6 failed / 113 skipped** |
| 6 个失败 | 5 × `test_agent.py`（他人 dirty `core/agent/nodes.py`）+ 1 × `test_config.py::test_default_llm_fallback_order`（本地 `backend/.env` 的 `LLM_FALLBACK_ORDER=longcat`）——**均非本任务引入** |
| `ruff check <本次改动文件>` / `npx vue-tsc -b` / `npx vite build` | 全 EXIT 0 |
| 线上资产 | **18/18** JS = 200 + `application/javascript` |

**测试写库与污染**：管理端 jobs 用例会留下 `测试岗位_*` 等岗位行（历史累积，属正常）；本会话新增用例都用前缀 + 精确清理（`b22_*`/`b23_*`/`b22api_*`/`b23api_*`），跑完 `companies=0 / job_raw_data=0 / job_match_records=0 / job_company_links=0`。

---

## 七、数据库与迁移现状

- **25 张表**（`job_company_links` 为本次新增）；`apply_ddl.py` 共 24 步 = **8 表 + 6 列 + 1 外键 + 9 索引**，连跑两次：`created=24/skipped=0` → `created=0/skipped=24`
- alembic 链：`… → b8d0f2a4c6e8 → c9e1a3b5d7f9 (head)`；本文件仅作仓库一致性，**别在开发库执行**
- 关键列：`job_profiles.company_id`（主公司，SET NULL）、`data_import_jobs.stats`（persist/enrich 统计）、`users.qq/wechat`（列已就绪，**B2-4 才接 ORM/接口**）、`job_profiles.source_url/enrich_stats`（B3 用，列已就绪）
- 数据现状：`job_profiles=225 / profile_snapshots=85 / job_match_embeddings=68 / users=1520`，其余业务表 0 行

**线上模型配置（用户自己配的，别删）**：供应商 `deep seek`（name 含空格，base `https://api.deepseek.com`，key `sk-***91d8`，enabled）+ 模型 `deepseek-flash`（chat，enabled）。`llm_routes` 为空 → **网关运行时默认模型 = `deep seek:deepseek-flash`**（连通性实测 pong）。导入/简历解析/报告都会走它。

---

## 八、本次会话沉淀的架构约定（新会话别踩反）

1. **导入流水线现在是 7 阶段**：`load → clean → dedup → quality_judge → extract → portrait → persist`；进度映射 `portrait=92 / persist=100`（前端 `progress_pct` 契约不变）。
2. **导入真的落库了**（`job_raw_data + job_profiles + companies + job_company_links`），行级 SAVEPOINT 容错；统计写 `data_import_jobs.stats.persist`（已通过 `ImportJobResponse.stats` 暴露）；原「一条不写」的回归用例已按其注释改为「只写该写的那几行」。
3. **合并优先级**：LLM 提取 → LLM 画像 → 清洗后的原表值最后合并；**空值不覆盖**（`_overlay_non_empty` / `_pick`）→ 表格空单元格时 AI 解析值可用。
4. **公司**：`upsert_company` 幂等（占位值不入库）；`job_profiles.company_id` = 主公司（首次为准）；`job_company_links` 记全部在招公司（`hit_count` 累加）；`companies.job_count` = `count(distinct job_profile_id)`；`POST /companies/sync` 回填 + 重算（幂等）。
5. **模型配置**：`app/core/llm/registry.py` 快照 + `reload_registry()` + `invalidate_llm_registry()`（写配置后必须调）；`FunctionKeyMeta.wired=False` 表示调用点未接（`job_link_extract` 就是）；embedding 出口统一 `DimCheckedEmbeddings`（`vector(1024)`）。
6. **匹配明细**：同一快照**覆盖**写（先删后插）；`status=failed` = 单岗位打分失败（整轮失败不落行）；学生端 `MatchRunResponse` 契约未变。
7. **测试里的落库**：跑真流水线的用例必须把 `import_pipeline.node_persist` 换成空替身（注意**先 patch 再 compile**，图在 `add_node` 时就捕获函数对象），否则会写库 + 池化连接跨事件循环（S1 的坑）。
