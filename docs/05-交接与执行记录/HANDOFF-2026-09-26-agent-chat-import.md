# 接续总结：Agent 链 / Chat 可用性 / 导入体裁自适应（截至 2026-09-26）

> **用途**：新窗口续做。本文件是本次会话（B2-4 → 附件① → 决策② → ③ → ④ → Agent 链 → 系统配置 → P1 导入 → 导入体裁自适应）的完整交接。
> **主计划文件**：`docs/superpowers/plans/2026-09-23-admin-batch2-link-enrich.md`（已入库）—— 本次新增了 **§2.8.1 / §2.9 / §2.10 / §9 / §11 / §13 / §14 / §15**。
> 前一份交接：`docs/HANDOFF-2026-09-25-admin-batch2.md`（B2-0→B2-5）。

---

## 一、任务进度在哪读（优先级）

| 优先级 | 位置 | 内容 |
|---|---|---|
| ① | 主计划 `2026-09-23-admin-batch2-link-enrich.md` | 🧭 接续指引 + §0 状态表 + 交付记录（§2.8/2.8.1/2.9/2.10/13/15）+ **§9 干净验收栈** + **§11 Chat 系统 C 阶段与总排序 P0–P8** + §14 线上模型现状 |
| ② | `git log --oneline -20` | 每个 commit 一步交付（本会话 16 个，见 §三） |
| ③ | 本文件 | 本次会话的坑、环境、在飞任务、待办（主计划里没有的） |
| ④ | `2026-09-20-admin-console.md`、`2026-09-20-admin-s7-import-pipeline.md` | 批 1/S7 父计划 —— ⚠️ **未提交**，仅本地 |

**新窗口开场白模板**：

```
读 docs/HANDOFF-2026-09-26-agent-chat-import.md 与 docs/superpowers/plans/2026-09-23-admin-batch2-link-enrich.md
的「🧭 接续指引」+ §11 + §15，先做【任务：数据卫生清理】，再按 §11 的 P2（岗位去重粒度方案）继续。
遵守 D5（实现→档 1 证据→等「过」→精确 git add→一次 commit）/ D6 不动清单，严禁 git add -A。
```

---

## 二、环境

| 项 | 值 |
|---|---|
| 路径 | `D:\code\Qoder\student job agent` |
| 分支 / HEAD | `master` / **`78d0896`**（+ 本次未提交的 3 个文件：`backend/scripts/cleanup_test_data.py`、`backend/app/schemas/admin.py`、两份 docs） |
| 管理端 | http://localhost/admin/ （`s7admin` / `S7admin12345`）；学生端 http://localhost/ |
| 后端容器 | `career_backend`：bind mount + `--reload` → **改 Python 即时生效**（本会话全程如此） |
| 前端部署三步 | `docker compose build <admin-frontend\|student-frontend>` → 刷卷 `docker run --rm -v studentjobagent_admin_frontend_dist:/target <img> sh -c "rm -rf /target/* && cp -a /app/dist/. /target/"` → `docker compose restart nginx` |
| 资产巡检 | **必须用卷内文件名**（本地/容器 hash 不同）；用错名字 nginx 会用 index.html 兜底返回 200 + ~692B 伪装成"正常" |
| 干净验收栈（§9） | `pwsh scripts/verify-export.ps1` → `docker compose -f docker-compose.yml -f docker-compose.verify.yml up -d verify-backend`（**仅已提交代码**，端口 8012；用完 `rm -sf`） |
| DDL | 唯一路径 `python backend/scripts/apply_ddl.py`（幂等，**无破坏性语句**；本库**没有 alembic_version**，别跑 `alembic upgrade`） |
| Docker Desktop | 本会话自己停了 1 次：`C:\Users\Lenovo\AppData\Local\Programs\DockerDesktop\Docker Desktop.exe` |

**Windows / PowerShell 坑（本会话新增，务必记住）**
1. `.ps1` 必须存 **UTF-8 with BOM**：无 BOM 时 PS 5.1 按 ANSI 读，中文注释乱码会**连带破坏语法**（实测 `verify-export.ps1` 首次直接 ParserError）。
2. PowerShell 管道按文本处理 → **二进制 tar 不能直接管道**：用 `git archive --format=tar -o 文件` 再 `tar -xf`。
3. 内联 `python -c "…"` 里的双引号会被 PS 吃掉（`SELECT count(*)` 曾因此报语法错）→ **写临时脚本文件**，别内联。
4. 多部分上传用 `curl.exe -F`（PS 5.1 无 `Invoke-RestMethod -Form`）；本会话改为 **Python 手搓 multipart** 也很顺。
5. 容器内跑 python 要带工作目录与 PYTHONPATH：`docker exec -e PYTHONPATH=/app/backend -w /app/backend career_backend python /tmp/x.py`（脚本放 /tmp 时 `app` 不在 sys.path）。
6. 中文输出加 `$env:PYTHONIOENCODING="utf-8"`；**控制台乱码 ≠ 文件坏了**（用 read/grep 工具确认）。
7. 临时脚本放 `.dsh-tmp/`，提交前删掉；**精确 `git add`**（`.dsh-tmp/` 未被 gitignore，但从不 `add -A`）。

---

## 三、本次会话已交付（全部入库）

| commit | 交付 |
|---|---|
| `6c388ec` | **B2-4** 用户字段 `users.qq/wechat` + 角色白名单（`app/core/roles.py` 唯一来源）+ 用户管理改造（编辑弹窗/状态开关/删除确认） |
| `ba2b958` | **附件①**：删除用户时清理其简历磁盘文件（路径前缀校验 + 空目录清理） |
| `8919aae` | **决策②**：未显式绑定 `default` 即视为「没有默认模型」（删掉"取第一个可用模型"的隐式兜底） |
| `a6ebfe6` | `users` 权限收紧后的测试契约（admin-only 列表 / 他人资料 403） |
| `5d8e9f2` | **④ 干净验收栈**：`docker-compose.verify.yml` + `scripts/verify-export.ps1` + `.gitignore` |
| `2d62770` | **Agent 链修复**：chat 可自主调工具（RunnableConfig 传参 + 安全闸门 + 免责声明 + `tool` 事件 + 修 `astream_events` 键名 bug）+ 学生端「正在调工具」提示 + 学生端 `.dockerignore` |
| `4073916` | **P1 导入健壮性**：行数上限改为配置（默认 100）+ 清洗阶段丢弃空岗位名行 |
| `add888d` | **系统配置**：新增「连通性测试」tab + 移除旧版 AI 配置（5 个端点/4 个 schema/ORM 模型/面板）+ **DROP `ai_configs`** |
| `e9ad2a9` | **导入体裁自适应 A/B/C**：`schema_detect`（列归一化 + 体裁检测）+ 自适应质检口径 + D 级行归档 + 导入页「统计」卡片 |
| docs 提交 | `b681357` `36ee35f` `aafff69` `a81da58` `664de5a` `cb34c4c` + 本次 docs |

**本会话修掉的真 bug（8 个，全都有实测证据）**

| # | bug | 证据 |
|---|---|---|
| 1 | `frontend/student` 缺 `.dockerignore` → 宿主 `node_modules` 覆盖进容器 | 构建抛 `TypeError: The "paths[1]" argument must be of type string`；补文件后成功 |
| 2 | 删除用户对有简历/对话者 **500**（`chat_sessions`/`resumes` 是 NO ACTION 外键） | 1520 用户里 **11 个删不掉**；按 FK 顺序删后 204 |
| 3 | `_remove_resume_files` 用 stdlib `logging` 却写 `{}` 占位符 → `TypeError` 在删除请求里炸 | 「目录外文件不许删」那条负例测试抓到 |
| 4 | `astream_events` 事件键读成 **`kind`**（实际是 **`event`**）→ 整条流被丢弃 | 线上回答只剩追加的免责声明（`answer_len=34`）；修后 668 |
| 5 | `nodes.py` 曾被改成模块级全局上下文（并发不安全）且**无人调用** → agent 链失效 | 5 个单测红；回退 RunnableConfig 后全绿 |
| 6 | 导入行数上限**硬编码 50**（注释承诺的 `settings.import_max_rows` 从不存在） | 用户 86 行文件只被读前 50 行 |
| 7 | 质检口径 + 列映射**结构性排斥职业发展路线表** | job #852：84 条**丢 81**；A/B/C 后 job #853：**82/84 通过** |
| 8 | 旧版 `ai_configs` 面板/端点仍在，且表内 174 行全是测试垃圾 | 删除后表 25→24 张，接口全 404 |

---

## 四、P1 真实数据导入：**已完成**（job #853）

用用户磁盘上已有的 `backend/uploads/import/336_job_infor.xlsx`（86 行）重跑 —— **不生成任何数据**。

```
job #853  status=completed  total=86  processed=86  ok=82  err=2
stats = {
  "schema": {"genre":"career_roadmap","fields":["description","requirements","title","序号"],
             "has_career_markers":true,"has_recruiting_fields":false},
  "persist": {"raw_written":82,"profiles_new":79,"profiles_updated":3,
              "raw_written_rejected":2,"failed":0,"errors":[]}
}
落库核对：job_raw_data=87（3 旧 + 82 新 + 2 归档）｜ job_profiles 真实画像 ≈ 82 ｜
          companies=0 ｜ job_company_links=0 ｜ D 级归档（source=import:rejected）= 2
```
- **质检 82/84 通过**（修复前 3/84）；2 行未过是 **LLM 调用超时**（`测试开发` / `数据分析师`，`D 级(0分)`）→ 由 **C 层归档**进 `job_raw_data`，不丢数据
- 归档行的 `requirements`/`description` 完整可读（`核心技能：…\n所需证书：…`、`岗位晋升：…\n换岗方向：…`）→ **A 层归一化确认生效**
- `companies=0` 符合预期：该文件**没有公司列**（等用户第二份表）
- ⚠️ 统计口径提醒：用 `title NOT LIKE '测试%'` 数"真实画像"会把 **`测试开发`/`测试工程师`** 这类真实岗位名一起排除（少算 2 条），以 `stats.persist` 为准
- 核对方式（随时）：管理端「数据导入」→ 任务 #853 → 点 **「统计」**；或查 `data_import_jobs.stats` / `job_raw_data.source`

---

## 五、下一步（用户已确认的顺序，见主计划 §11.4）

| 序 | 阶段 | 状态 |
|---|---|---|
| P0 | Agent 链提交 + 绑 `default` | ✅ 已完成（`2d62770`；用户已绑 `longcat:LongCat-2.0`） |
| P1 | 导入健壮性 + 重跑真实数据 + 落库核对 | ✅ 完成（`4073916` / `e9ad2a9`；**#853 已落库：82 行入档 + 2 行 D 级归档**，见 §四） |
| P1b | **数据卫生**：清掉测试数据 | ✅ **已完成（2026-09-26 本次会话）**：删 4716 行 + 977 个文件；交付态只剩 7 张非空表（`job_raw_data` 87 / `job_profiles` 82 / `data_import_jobs` 5 / `llm_*` 7 / `users` 1）。脚本 `backend/scripts/cleanup_test_data.py`（默认 dry-run、备份到仓库外、按归属删、可反复用）。详见主计划 **§16** |
| P2 | **岗位去重粒度改 `(岗位名, 公司)`** | ✅ **已交付（`7b8d959`）**：生成列 `job_profiles.title_key` + 唯一索引 `(title_key, company_id) NULLS NOT DISTINCT`；同名不同公司 = 2 条画像。用户拍板 4 问 + 我另定 3 条（收养语义/城市不在键里/重复建岗 409），详见主计划 **§17** |
| P2b | 复验 P2 时实地发现并修掉「**管理端删除岗位必 500**」 | ✅ **已修（2026-09-27）**：`job_match_embeddings` 外键是 NO ACTION（三张子表里唯一漏 CASCADE 的），而 `create_job` 会写向量行 → 有向量的岗位删不掉；顺带把 CASCADE 掉关联行后**没人重算的 `companies.job_count`** 一起追平。详见主计划 **§18** |
| P3 | **C1 chat 基座**：`viz` SSE 事件 + `chat_messages.viz` DDL + 路由 L1 规则层 + 前端渲染挂载点 | ✅ **已实现（2026-09-27，未提交）**：新增 `core/chat/{viz,router,workflows}.py` + `chat_messages.viz JSONB` + 管理端 `VizPreview.vue` 渲染（**挂载点 A**，因学生端在不动清单）；L1 命中即走 0-token 工作流 `job_catalog`（真栈实测 **0.18s**、无模型调用）。详见主计划 **§19** |
| P4 | **C2 零成本只读工具**：岗位/公司/分布/快照 | 未开工。**开工前先看 §20**：数据侧先补了一轮（P4a） |
| **P4a** | 开 P4 前摸数据 → **发现 portrait 静默失败**，先做确定性回填 | ✅ **已完成（2026-09-27，`4d5a190`）**：新增 `certificates` 列 + `core/job_agent/career_fields.py` 解析器 + `scripts/backfill_career_fields.py`；回填 **238 处**（career_path 82/82、transition_paths 74/82、certificates 82/82）。详见主计划 **§20** |
| **P4b** | **岗位信息 vs 岗位画像分离**（用户要求）+ 重跑 portrait | ✅ **已完成（2026-09-27）**：新增 `field_groups.py`（两组字段唯一真相 + 互斥断言）与 `apply_job_portrait()` 白名单写入器；岗位信息三列改由源文本确定性解析；**重跑画像 82/82 成功**、自检「岗位信息 12 列一字未变」；五维有区分度 **4 → 81**。顺带修掉"模型换键名 → 静默落默认值"。详见主计划 **§21** |
| P5 | **C3 雷达图对比**：先出六维口径分析 → 多序列雷达 + `job_compare`/`gap_analysis` | 未开工（用户标"很重要"） |
| P6 | **B3-1（依赖 `lxml`+`trafilatura` 已批）→ C4 `link_fetch` 工具 → B3-2 → B3-3** | 未开工 |
| P7 | C5 知识库入库 + 嵌入 key；C6 工具调用/token 统计 | 未开工 |
| P8 | 卫生项（见 §九） | 可穿插；**新增 2 项**：`test_api` 有一批用例依赖"库里已有测试数据"（干净库上会红）、"跑测试"与"库干净"互相冲突 |

> ⚠️ **本次会话新增的两条必读**（详见主计划 §16）：
> ① **`default` 路由当前未绑定**（`llm_routes` 只有 `job_quality` 一行）—— §14 的记录已过期，
> 实际生效是容器 env `LLM_DEFAULT_MODEL=deepseek`；**下次开工第一件事建议让用户在「系统配置 → 功能路由」重绑 `default`**。
> （**2026-09-27 复验：仍未绑定**，`GET /admin/system/routes` 仍是 `source=env`。）
> ② 真实画像的 `transition_paths`/`outlook`/`career_path` 是**多形状 JSONB**，schema 只收 `dict` 会让
> 「岗位管理」整页 500 —— **已修**（`11db841`）。
>
> ⚠️ **2026-09-27 新增第三条必读（P4a 查出，P4b 已修）**：`portrait_builder` 的 `except`
> **返回 `_DEFAULT_PORTRAIT` 兜底**（五维全 3 / outlook「成熟」/ career_paths 空 / summary 空），
> 只留一条 warning → **#853 的 82 行里约 73 行是默认值**（五维同分 78、outlook 逐字默认 76、
> summary 空 74，真正成功过仅 **9** 行），而 `stats` 却写着 `failed: 0, errors: []`。
> **所以"导入成功"不等于"画像有内容"**。P4b 已修（重试 + `portrait_ok` + `stats.portrait`）
> 并**重跑全部 82 条**（详见主计划 **§20 / §21**）：五维有区分度 **4 → 81**、summary 非空 **8 → 82**。
> ⚠️ 修的过程中还查出**第二层原因**：模型会**换键名**（`five_dimension_ability`/`profile_summary`/
> `development_outlook`）→ 解析器取不到值就静默落默认值。提示词已钉死 JSON 模板 + 解析器加了
> 别名表与可用性校验。

**待用户提供**：一份含 **公司 / 城市 / 薪资 / 链接** 的岗位表。
用户明确要求（原话要点）：**"一张表可能是薪资、公司等一起上传，你要自己检测有没有公司相关字段再写入；后期网页自动爬取、自动填入字段也一样"** → 已落进 `schema_detect`（通用检测层），后续 C4/B3 必须复用同一套归一化。

---

## 六、数据卫生（P1b）—— ✅ **2026-09-26 本次会话已完成**

**结果（交付态）**：24 张表里只有 **7 张非空** —— `job_raw_data` 87、`job_profiles` 82、
`data_import_jobs` 5、`llm_models` 3、`llm_providers` 3、`llm_routes` 1、`users` 1（仅 `s7admin`）。

| 项 | 清理前 | 已删 | 清理后 |
|---|---|---|---|
| `users` | 2181 | 2180 | **1** |
| `data_import_jobs` | 882 | 877 | **5**（238/239/336/852/853 真实上传） |
| `job_profiles` | 397 | 315 | **82**（#852 3 + #853 79） |
| `chat_messages`/`chat_sessions` | 137/100 | 全部 | 0 |
| `profile_snapshots`/`student_profiles` | 131/112 | 全部 | 0 |
| `report_records`/`resumes` | 53/28 | 全部 | 0 |
| `dimension_scores`/`job_match_embeddings` | 715/68 | 全部 | 0 |
| `dimension_weights` | 272（**全是测试权重**） | 全部 | 0 |
| 磁盘 `uploads/import` / `user_<id>` / `output/reports` | — | 829 / 119 / 29 个文件 | 留 5 个真实 xlsx |
| 合计 | — | **4716 行 + 977 个文件**（跑完测试后复跑又删 376 行） | — |

**工具**：`backend/scripts/cleanup_test_data.py`（**新增，默认 dry-run**）
- `--apply` 才真删；删除前把**将被删的每一行**导出 CSV 到**仓库外** `%TEMP%\sjv-cleanup-<ts>`（备份目录在仓库内直接拒跑）；
- 单事务、按外键顺序（子表→父表）；
- **按"已核对的测试命名模式"删**，不匹配的一律保留；子表按**归属**删
  （`user_id IN (SELECT id FROM users WHERE <测试模式>)`），**不是** `WHERE TRUE` —— 以后有真实数据也不会被误删；
- 事务内自检真实数据一行不少（真实岗位 82 / 真实导入任务 5 / `job_raw_data` 87 / 保留账号 1）后提交；
- **幂等**：清洗后再跑一次 `命中 0 行`（exit=0）。**以后每跑一次全量测试就复跑一次**。

**新增的 `--delete-user`**：全库只有 3 个用户不匹配任何测试模式 —— `s7admin`（`KEEP_USERS` 保底）、
`admin`(486)、`zhijuezhao`(485)；后两个经用户 2026-09-26 确认**一并删除**（用 `--delete-user` 传入）。

⚠️ **两个必须记住的坑**：① `dimension_weights` 一开始被误判成"配置表"没删，实测 288 行
`job_category` 全是 `测试类别_/重复类别_/更新类别_/筛选类别_+时间戳`（**无一行真实配置**）→ 已补成删除规则；
② 脚本用 `.format()` 拼子查询时，`TEST_USER_WHERE` 正则里的 `{6,}` 会被当成格式字段抛 `KeyError`
→ 只替换显式含 `{users}`/`{jobs}` 的规则。

**清理原则（仍然适用）**：只删**可确认**的测试行 → 每类给出删除前后计数 → **先备份到仓库外** → 按外键顺序删。
**不要**按"看着像"删。


---

## 七、别踩反的约定（本次会话新增或强化的）

1. **导入是 7 阶段**：`load → clean → dedup → quality_judge → extract → portrait → persist`；进度映射 `portrait=92 / persist=100`（前端 `progress_pct` 契约不变）。进度**按阶段**更新（阶段内不刷新百分比）→ 长任务看起来"卡住"是正常的。
2. **导入体裁自适应（A/B/C，§15）**：`schema_detect.normalize_rows` 做**两阶段检测**（合并前判特征、合并后取字段集）；体裁 `job_posting|career_roadmap|mixed|unknown`；**只有纯 job_posting 用原质检口径**；检测结果写 `data_import_jobs.stats.schema`。
3. **空值不覆盖**：`_overlay_non_empty` / `_pick`（表格空单元格不抹掉 AI 解析值）。
4. **D 级行不丢弃**：写 `job_raw_data`（`source=import:rejected`、`is_active=False`），不生成画像。
5. **公司语义**：`job_profiles.company_id` = 主公司（**首次为准**）；`job_company_links` 记全部在招公司（`hit_count` 累加）；`companies.job_count` = 关联表 `count(distinct job_profile_id)`；`POST /companies/sync` 回填幂等。
6. **模型配置**：`registry` 快照 + `reload_registry()` + `invalidate_llm_registry()`（写配置后必须调）；`FunctionKeyMeta.wired=False` 表示调用点未接（`job_link_extract` 就是）。
7. **决策②（§2.9）**：未显式绑 `default` = **没有默认模型**，`_resolve_chain`/`get_model` 抛可执行错误；**别再恢复"取第一个可用模型"**。
8. **Agent 链（§2.10）**：依赖必须经 `RunnableConfig.configurable` 逐次传入（**禁模块级全局**：并发会串会话）；LangChain 事件键是 **`event`** 不是 `kind`；输入安全闸门=确定性拒答（不靠模型自觉）；输出统一追加免责声明（幂等）；`recursion_limit` 默认 12。
9. **SSE 契约**：`token` / `tool`(start|end) / `done` / `error`；学生端只处理 token/done/error，未知类型忽略 → **新增事件类型不需要动前端**。
10. **匹配明细**：同一快照**覆盖**写（先删后插）。
11. **测试里跑真流水线**：必须把 `import_pipeline.node_persist` 换成空替身（**先 patch 再 compile**，图在 `add_node` 时就捕获函数对象）。
12. **岗位去重粒度 = `(岗位名, 公司)`（P2，§17）**：`job_profiles.title_key` 是**生成列**（`lower(regexp_replace(btrim(title),'\s+',' ','g'))`），
    **永远不要手写**；唯一索引 `uq_job_profiles_title_company (title_key, company_id) NULLS NOT DISTINCT`。
    归一化规则的**单一来源**是 `app/core/dedup_keys.py`（Python）与 `apply_ddl.py`（SQL），两处必须一致。
13. **"公司未知" ≠ "另一家公司"**：没有公司列时 `company_id IS NULL` 只是"未知桶"；含公司数据首次出现会
    **收养**那条 NULL 画像（不然"先导职业路线表 → 再导含公司表"会把同一岗位裂成两条）。反向亦然：
    已有带公司画像时，无公司行只更新它、不裂分。
14. **城市不在去重键里**：同公司同岗位名、城市不同 → 同一条岗位。要改成"同岗多城市各一条"得动键 + 唯一索引。
15. **管理端手工建/改岗位**：撞 `(title_key, company_id)` 返回 **409**（不是 500）；前端若显示原始报错需要相应处理。
16. **`company_count` / 「在招公司」按 `title_key` 汇总**（不再是单条画像的关联行数）—— P2 后每条画像只属一家公司。

---

## 八、测试基线（交接实测）

| 套件 | 结果 | 说明 |
|---|---|---|
| `pytest tests/test_api`（全量，**脏库**） | **233 passed / 0 failed / 20 skipped / 8 errors** | 2026-09-26 本次实测。8 个 error 全是既有 async teardown 噪音（`Event loop is closed` 家族）；**A/B 对照证明与本次改动无关**（`git stash` 后重跑逐项相同） |
| `pytest tests/test_api`（全量，**刚清理完的干净库**） | **3 failed** / 214 passed / 26 skipped / 18 errors | ⚠️ 3 个红是**既有测试卫生问题**：`test_admin_matching.py` 拿"库里第一条快照"当测试对象且守卫不全（干净库→红）；同文件另几处会正确 skip。**别误判成本次回归** |
| `pytest tests/test_api`（全量，**2026-09-27 复验**） | **229 passed / 0 failed / 28 skipped / 8 errors** | P2b（删岗位 500）修复后实测。**0 新增失败**，8 个 error ID 与"脏库"行相同；passed/skip 分摊与脏库基线不同仍是**干净库**造成的（即上两行记的既有卫生问题 → P8）。定向用例 `test_admin_jobs.py + test_admin_companies.py` = **28 passed** |
| `pytest tests/test_core`（**2026-09-27 C1 后**） | **498 passed / 3 failed / 107 skipped** | C1 新增 39 例（`test_chat_router.py` 31 + `test_chat_workflows.py` 8）；3 个红与上一行**同一批**容器 env 覆盖，**0 新增失败** |
| `pytest tests/test_api`（**2026-09-27 C1 后**） | **234 passed / 0 failed / 27 skipped / 8 errors** | C1 新增 4 例（chat 2 + admin chat 2）；**0 新增失败**，8 个 error ID 不变。**C1 没改任何既有用例**（L1 规则刻意写窄，不抢带条件的问题） |
| `pytest tests/test_core`（**2026-09-27 P4a 后**） | **513 passed / 3 failed / 107 skipped** | P4a 新增 15 例（`test_career_fields.py`）；3 个红仍是同一批容器 env 覆盖，**0 新增失败** |
| `pytest tests/test_core`（**2026-09-27 P4b 后**） | **525 passed / 3 failed / 107 skipped** | P4b 新增 12 例（`test_job_field_separation.py`）；3 个红同上，**0 新增失败** |
| `pytest tests/test_api -k admin -q`（干净库） | **170 passed / 8 skipped / 0 failed** | 8 个 skip 是 `库里没有聊天消息/暂无画像快照/暂无报告记录` —— 清理的**必然结果**（脏库时是 178 passed） |
| `pytest tests/test_core -q`（**容器内**跑） | **453 passed / 3 failed / 107 skipped** | 3 个失败全是**环境变量覆盖**导致：用例断言的是 `Settings()` 的**默认值**，而容器 env 有 `APP_ENV=production`、`APP_PORT=8001`、`LLM_FALLBACK_ORDER=deepseek,qwen,longcat` → `test_default_app_env` / `test_default_app_port` / `test_default_llm_fallback_order` 必红。**非代码问题**。（交接基线的 455/1 是**宿主机**跑法，宿主只多一个 `.env` 的 `LLM_FALLBACK_ORDER=longcat` → 少红 2 个）|
| `ruff`（改动文件） | EXIT 0 | — |
| `vue-tsc -b` / `vite build`（admin & student） | EXIT 0 | — |
| 线上资产 | admin **35/35**、student **50/50** | 用**卷内文件名**逐个 GET 断言 200 + content-type |
| 整体 skip 的旧测试文件 | `test_schemas.py`、`test_database.py` | 二者顶部有 `pytestmark = pytest.mark.skip(...)`，改动其中断言不会执行 |

> ⚠️ **"跑全量测试"与"保持库干净"互相冲突**（测试连的就是 dev 库）：本任务的做法是
> **先跑测试拿证据 → 再复跑 `cleanup_test_data.py` 把库还原干净**。别指望测完库还是干净的。

---

## 九、数据库与运维备忘

- **24 张表**（本会话 DROP 了 `ai_configs`：174 行测试垃圾，备份在 `%TEMP%\sjv-backup-ai-configs\ai_configs.csv`）
- `apply_ddl.py` **28 步（8 表 + 9 列 + 1 外键 + 10 索引）**；⚠️ 每次改 DDL 记得同步这里与主计划（P2 加了
  `title_key` 生成列 + `uq_job_profiles_title_company`，C1 加了 `chat_messages.viz`，P4a 加了
  `job_profiles.certificates`）；**本库不跑 alembic**；⚠️ 历史迁移 `ca67e30eea59_init_all_tables.py` 仍会创建 `ai_configs`（只在"用 alembic 从零建库"的环境里表现为一张无映射空表；要彻底一致需新增 drop 迁移，用户暂缓）
- 线上模型（§14）：`deep seek:deepseek-flash`（#26）、`longcat:LongCat-2.0`（#215）、`qwenai:qwen3.7-text-embedding-flash`（#216，embedding，**未绑路由**）；embedding 走 env `text-embedding-v4`
- **路由绑定现状（2026-09-27 实测）**：`llm_routes` **只有 2 行** —— `job_quality → longcat:LongCat-2.0`、
  `job_portrait → deep seek:deepseek-flash`（P4b 为了让重跑 portrait 能跑而绑的）。
  ⚠️ **`default` 仍未绑定** → 其它功能键（`job_extract`/`resume_parse`/…）都会"无默认模型"失败；
  env 的 `LLM_DEFAULT_MODEL=deepseek` **不是有效网关键**（别被它误导）。
  ⚠️⚠️ **跑 `test_api` 会解绑 `job_portrait`**：`test_admin_llm_config.py` 423 行绑、442 行解绑，
  而测试连 dev 库 → **每次跑完全量 `test_api` 都要重绑 `job_portrait`**，否则导入的画像会整批落默认值。
- ⚠️ **longcat 约 25s/次调用**（deepseek 约 0.7s）→ 导入 84 行 × 3 阶段 ≈ 1.5 小时
- 导入 API 两步：`POST /api/v1/admin/import/upload`（multipart）→ `POST /api/v1/admin/import/{id}/process` → 轮询 `GET /{id}/progress`
- 连通性测试入口：管理端「系统配置 → **连通性测试**」（当前生效模型一键测 + 全量并发测）
- 待优化（低优先，用户已知悉）：
  1. 质检对职业路线表可用**规则替代 LLM**（0 token，省 1/3 调用与等待）；
  2. `LLM_REQUEST_TIMEOUT=60s` 对 longcat 偏紧 → 建议 120s + 一次重试（#853 的 2 条失败很可能就是超时）；
  3. `序号` 列未映射，会作为噪音进入质检 payload；
  4. `uploads` 命名卷实际没被使用（`UPLOAD_DIR=./uploads` 落在宿主 `backend/uploads/`），要理顺需改 `docker-compose.yml`（**不动清单**）；
  5. `uploads/import/` 有 577+ 测试 CSV；报告 `word_file_path` 22 条里 17 条文件不存在；
  6. `core/agent/base.py` 的 `ReActAgent` 无调用点（死代码）。
- ⚠️ **前端产物在两个命名卷里**（`admin_frontend_dist` / `student_frontend_dist`），
  Docker **只在卷为空时**才从镜像播种 → 改完前端 `docker compose up -d --build <svc>`
  **重建容器并不会刷新卷**，`/admin/` 还是旧构建。刷新方式见主计划 **§19.7**。
  验证口径：卷内**每个资产**逐个 GET 断言 200（admin 现 **34/34**）。

---

## 十、不动清单（他人 in-progress，别改别 stage）

`backend/app/api/v1/auth.py`、`backend/app/api/v1/users.py`、`docker-compose.yml`、`frontend/student/**`（学生端重构：多个 `??` 新组件 + `D` 删除）、`backend/alembic/versions/c7d9e1f2a3b4_*.py`、`backups/`、`frontend/admin/tsconfig.tsbuildinfo`（构建产物）。

> 注：`chat.py` / `nodes.py` 原本也在他人手里，**本会话已由用户明确要求接管并提交**（`2d62770`），其原始 dirty 版本备份在 `%TEMP%\sjv-dirty-backup-20260926-125557\`。
> 工作区还有一批与本任务无关的 `M`/`D`（`frontend/admin/preview/*`、`frontend/layout-previews/*`、学生端旧视图删除等）——**不属本任务，别动**。
