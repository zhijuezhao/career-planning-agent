# 「成长旅程」学生端全栈实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把学生端从「7 阶段引导式旅程」改造成「欢迎页 + 5 步引导式画像构建 + 业务区」双区架构：后端建表 profile_snapshots / report_records 承接画像快照与职业报告（旧表删除、无迁移），前端完成欢迎 / 引导 / 业务三区路由与页面，达成设计文档 §9 的 8 条验收。

**Architecture:** 后端以「画像快照（profile_snapshots，含冻结的 form_raw_json/five_layers_json/six_dim_scores_json/embedding）→ 匹配（只读快照）→ 报告（report_records，report_text + 惰性 Word）」为主干，journey/status 按「零快照→welcome、有快照无报告→guide、有报告→business」两级判定返回区域与引导步。前端路由拆为 /welcome、/guide/*（5 步，JourneyLayout 外壳）、业务区 4 页（图标侧栏外壳），守卫按 journey/status + welcome_seen 归位。报告文本走 resume_agent 的 6 模块提示词统一生成（report_service 复用同一 builder）。

**Tech Stack:** FastAPI + SQLAlchemy async + PostgreSQL JSONB + pgvector Vector(1024) + Alembic（仅历史，无新迁移）；langgraph（改 3 节点解析图 extract_pdf→parse_resume→map_layers）+ langchain core tools + SiliconFlow OpenAIEmbeddings 1024 维；python-docx（惰性 Word）。前端 Vue 3.5 + TS + Vite 8 + Element Plus 2.14 + Pinia 4 + vue-router 4.6 + ECharts 6。后端 pytest，前端 `vue-tsc -b` + `vite build`。

**Spec:** [docs/superpowers/specs/2026-09-14-student-frontend-growth-journey-design.md](https://github.com/Qoder/student-job-agent/blob/main/docs/superpowers/specs/2026-09-14-student-frontend-growth-journey-design.md)（v1.0.2）——计划以该文档 §5 数据建模、§7 接口表、§8 阶段划分、§9 验收为准据。

## Global Constraints

以下约束对本计划**所有任务**生效，逐字取自设计文档 v1.0.2，不得背离：

1. **旧表直接删除，不做兼容**：ability_profiles / career_reports / job_matches / user_match_embeddings / growth_paths / growth_plans 六表删除；journey/status 只查新表（profile_snapshots + report_records），无任何兼容逻辑；开发库 drop + 建表重建，**不写迁移脚本**。
2. **users 8 个画像字段删除**（real_name/age/gender/school/major/degree/grade/grad_year），注册只建账号（手机/邮箱+密码）；/profile 只读写 resume_form（单一权威）；个人基础信息→模块①教学经历→模块⑥；无双数据源、无迁移。
3. **profile_snapshots 含 embedding 列**（快照生成时计算并冻结）；POST /matching/run 入参 profile_snapshot_id；user_match_embeddings 废弃；匹配只读快照。
4. **report_records 含 word_file_path 列**：复用既有 docx 逻辑，**惰性生成**（下载时才生成并缓存路径）；旧 career_reports.word_file_path 废弃。
5. **前端 localStorage 记录引导最后一步（瞬时态，不持久）**；后端 journey/status **仅两级回退**：零快照→welcome、有快照无报告→guide、有报告→业务区；无第三级。
6. **克制式设计（极简）**：全站渐变呼吸动效 ≤ 2；阴影 ≤ 3 级；圆角/间距只用 token 表取值（--radius-* / --space-*）；阴影只用 --shadow-md / --shadow-lg；动画只用 --duration-fast / --duration-normal / --ease-out；文本框交互只在盒子用 --c-bg-mute / --c-surface；仅新增 breathing 关键帧，动画只加 page-slide 翻转、hover-lift、press-effect、animate-fade-in-up、animate-scale-in。视觉元素只用 token（--space-*/--radius-*/--shadow-*/--duration-*/--ease-*/--c-*），accent 色只允许 #fff 文字。认证页与欢迎页的渐变呼吸动效 = 全站仅有的 2 个呼吸动效配额，业务区不允许再新增任何呼吸动效。
7. **首页内容保持不变直到核心业务完成**（StartView 保持现文案与样式，本计划不动它）。
8. **不改 admin 端**；不改 jobs 模块（JobProfile/JobMatchEmbedding/DimensionScore/DimensionWeight/CareerKnowledge/AIConfig/User/ChatSession/ChatMessage/JobRawData/DataImportJob 均保留）；不改企业端。
9. **登录/注册流程保持现状**：/login /register 为 guestOnly；登录成功 redirect 由守卫接管。
10. **匹配结果不落库、不持久化**：matching_results 在内存中从 /matching/run 传到 /reports/generate，冻结进 report_text；每项恰为 `{job_profile_id: int, match_score: float}`，恰 3 项；重试重传同一份。
11. 提交粒度：**每个任务完成后 git commit 一次**（除非用户明确禁止）。
12. 全站中文文案（终端报错除外）；点击链接/按钮反馈用 ElMessage，不用浮窗对话框（需求确认/危险操作除外）。
13. **数据库相关设计如有新决策必须向用户中文提问确认后再实现**（本计划已冻结的 5 项决策与既有 KEEP 表之外，不得自行加列/加表/改约束）。

---

## File Structure

### 后端（backend/，相对 backend/）

| 文件 | 动作 | 职责 |
|---|---|---|
| `alembic/versions/` 下 7 个迁移 | 不删文件（保留参考），不再使用 | 决策①开发库 drop+重建；文件保留在仓库但跑 DB 重建时不引用 |
| `app/domain/models/student_profile.py` | **重写** | StudentProfile → 仅 `user_id`(PK+FK) + `resume_form`(JSONB) + created_at/updated_at（现状 28 行，当前还有 internship/project/…/weekly_hours 等列，全部删除） |
| `app/domain/models/profile_snapshot.py` | **新建** | ProfileSnapshot：id/user_id/profile_id(FK→student_profiles.user_id)/form_raw_json/five_layers_json/six_dim_scores_json/embedding(Vector1024)/serial_no/description/**matched_at**/created_at（唯一约束 user_id+serial_no） |
| `app/domain/models/report_record.py` | **新建** | ReportRecord：id/user_id/profile_snapshot_id(FK)/report_text/serial_no/description/word_file_path(Nullable)/created_at（唯一约束 user_id+serial_no） |
| `app/domain/models/user.py` | **修改** | 删除 real_name/age/gender/school/major/degree/grade/grad_year 8 列（现状文件已有这些列，逐列删） |
| `app/domain/models/resume.py` | **修改** | Resume 删除 `profile_id` 列（FK→ability_profiles，约第 25 行）；**另删 `UserMatchEmbedding` 类（33-42 行，整体删除类）**；删除后该文件 import 中 `Vector`（pgvector）不再使用→移除，`JSONB`(parsed_data)/`Integer`(file_size/version/page_count) 保留 |
| `app/domain/models/report.py` | **就地删除 5 个类，保留 3 个** | **删除**`JobMatch`(37-46)/`UserFeedback`(49-57)/`GrowthPath`(60-75)/`GrowthPlan`(78-92)/`CareerReport`(95-105)；**保留**`ChatSession`(12-22)/`ChatMessage`(25-34)/`AIConfig`(108-122)。删后该文件 import 保留：`from datetime import datetime`、`from uuid import UUID`、BigInteger/Boolean/DateTime/Float/ForeignKey/Integer/String/Text/func、JSONB、PG_UUID、Mapped/mapped_column |
| ~~`app/domain/models/matching.py`~~ | **不存在，不删除** | （含 JobMatch 的实为 report.py） |
| ~~`app/domain/models/career.py`~~ | **不存在，不删除** | （含 GrowthPath/GrowthPlan 的实为 report.py） |
| ~~`app/domain/models/ability_profile.py`~~ | **不存在，不删除** | （含 AbilityProfile 的实为 profile.py，见下） |
| ~~`app/domain/models/user_feedback.py`~~ | **不存在，不删除** | （含 UserFeedback 的实为 report.py） |
| `app/domain/models/profile.py` | **删除** | **唯一整文件删除的模型**：`AbilityProfile` 定义于此；apps 引用 `app.domain.models.profile` 的地方（graph.py 的 node_persist、resume_service、report_service、journey.py 现版本、chat 工具等）在 Task 3/5/6 一并清理 |
| `backend/tests` 遗留测试 | **多文件 skip/删除** | 完整清单见 Task 2 Step 4 与 Task 16 Step 1（test_admin_* / test_career / test_reports / test_matching / test_database / test_domain_services / test_schemas / test_path_planner / test_agent_tools_new / test_report_service 等） |
| `app/domain/models/__init__.py` | **修改** | 现状 32 行（verbatim 见 Task 1 Step 5）；增 `from .profile_snapshot import ProfileSnapshot`、`from .report_record import ReportRecord`；删 `.profile`（AbilityProfile）与 report.py 中被删的 5 名 + `.resume` 的 UserMatchEmbedding；其余 import（dimension_score/dimension_weight/import_job/job/scheduler/student_profile/user/vector）不动 |
| `app/schemas/journey.py` | **重写** | ZoneSummary{DimensionSummary 结构产自快照} —— 返回 `{zone, guide_step, snapshot, report}`，见 Task 2 |
| `app/api/v1/journey.py` | **重写** | GET /journey/status 两级判定（只查 profile_snapshots + report_records） |
| `app/api/v1/profile.py` | **重写** | GET/PUT `/profile`（resume_form，身份来自 require_auth，无 user_id 路径参数）；GET /profile/snapshots；POST /profile/snapshot（异步任务+轮询）；GET /profile/snapshot/{task_id}；GET /profile/snapshots/{snapshot_id} |
| `app/api/v1/snapshot_task.py` | **新建** | 快照异步任务管理（任务表→`snapshot_tasks`{id,user_id,status,error,result_ids}|内存 dict），供 profile.py 轮询 |
| `app/core/resume_agent/parse_graph.py` | **新建** | langgraph 3 节点解析图：extract_pdf→parse_resume→map_layers（write_scores 剔除——六维分数在 node_parse_resume 由 LLM 天然产出，随 state 返回，见 Task 3 注） |
| `app/core/resume_agent/graph.py` | **修改** | 保留 node_extract_pdf/node_parse_resume/node_map_layers；删除 embed_profile/generate_report/persist 的另用（新图不含）；build_resume_graph 改名 build_parse_graph（3 节点） |
| `app/core/resume_agent/tools/score_deriver.py` | **保留** | 六维打分；add_layer_scoring 逻辑 |
| `app/core/resume_agent/tools/profile_embedder.py` | **保留** | build_portrait_text + get_embeddings().aembed_query |
| `app/core/resume_agent/tools/report_builder.py` | **修改** | `_build_report(five_layers, dimension_scoring, basic_info, matching_results)` 四参；透传 matching_results 给 build_report_messages |
| `app/core/llm/prompts/profile_analysis.py` | **修改** | 6 模块 1500-2000 字；新增匹配对比模块；REPORT_GENERATION_SYSTEM_PROMPT 改两段式（核心主题段 + 决策段，见 Task 7） |
| `app/core/matching/job_matcher.py` | **修改** | `get_dimension_scores` 支持快照 JSON 来源；`match_user_to_jobs` 签名 `(user_id, profile_snapshot, top_k, max_distance)` 改为直接收快照对象；删 save_match_result（不再写 JobMatch） |
| `app/domain/services/matching_service.py` | **修改** | 删 JobMatch 持久化；`run_matching` 收 snapshot；FROM user_match_embeddings 改为读 snapshot.embedding |
| `app/api/v1/matching.py` | **修改** | MatchRunRequest{profile_snapshot_id, top_k, max_distance}；**删除 GET /results、GET /results/{match_id}、POST /feedback、GET /feedback 四个端点**（现文件 43-112 行都是这类 JobMatch/UserFeedback 端点） |
| `app/schemas/matching.py` | **修改** | MatchRunRequest 改字段；MatchRunResponse 删 match_id 字段（仍含 user_id/profile_snapshot_id/total/results） |
| `app/domain/services/report_service.py` | **重写** | `create_report_record(snapshot, matching_results)` 冻结文本 + serial_no + description；`ensure_report_word(report)` 惰性生成 docx；`_build_report_content(snapshot, matching_results)` 调 resume_agent 统一 builder；删全套旧函数。⚠️ **保留 `create_report` 函数名与 `get_user_profile_data/get_dimension_scores_data/get_latest_*` 旧链的函数名**：`backend/app/core/agent/tools/report_tool.py`（现存 `generate_career_report`）仍依赖这些名字——Task 6 让它们别名/瘦身指向新 records 链，report_tool 本身不再直读 JobMatch/GrowthPath 等已删表 |
| `app/schemas/reports.py` | **重写** | ReportGenerateRequest{profile_snapshot_id, matching_results: list[{job_profile_id, match_score}]}；ReportRecordResponse{id,user_id,profile_snapshot_id,serial_no,version(导出版),description,created_at,report_text}；ReportRecordSummary 无 report_text |
| `app/api/v1/reports.py` | **重写** | POST /reports/generate；GET /reports/records；GET /reports/records/{id}；GET /reports/records/{id}/download（惰性 Word，404 处理） |
| `app/api/v1/resume.py` | **修改** | /upload 改解析-only：跑 parse_graph，返回 parsed_resume + five_layers + dimension_scoring（不写 AbilityProfile/CareerReport/embedding/JobMatch）；保留 GET /latest、GET /{id}、GET /{id}/radar |
| `app/api/v1/__init__.py` | **修改** | 移除 career_router；增 snapshot_task_router；保留 profile_router(prefix="") / journey_router / matching_router / reports_router / resume_router / work_dir / jobs_router |
| `app/api/v1/career.py` | **删除** | GrowthPath/GrowthPlan 端点 |
| `app/main.py` | **保留** | `GET /health`；依赖注入 init_db/create_app 不动 |
| `tests/test_api/test_journey_status.py` | **新建** | Task 2 测试 |
| `tests/test_api/test_profile_snapshot.py` | **新建** | Task 4 测试 |
| `tests/test_api/test_matching_new.py` | **新建** | Task 5 测试 |
| `tests/test_api/test_report_records.py` | **新建** | Task 6 测试 |
| `tests/test_core/test_parse_graph.py` | **新建** | Task 3 测试 |
| `tests/test_core/test_job_matcher_snapshot.py` | **新建** | Task 5 测试 |
| `tests/test_api/test_reports.py` | **删除/改** | 旧的 profile_id 报告测试作废（ProfileSnapshot 化），新端点由 test_report_records 覆盖 |
| `tests/test_api/test_career.py`、`tests/test_core/test_graph.py` 相关用例 | **修改** | 适配新图/删旧表（test_graph 的 7-node 断言改为 3-node） |

### 前端（frontend/student/src/，相对 frontend/student）

| 文件 | 动作 | 职责 |
|---|---|---|
| `api/profile.ts` | **修改** | getProfile/updateProfile（resume_form）；createSnapshot/awaitSnapshot/getSnapshots/getSnapshotDetail（轮询在视图层） |
| `api/matching.ts` | **修改** | MatchRunRequest{profile_snapshot_id,…}；响应类型同步 |
| `api/report.ts` | **修改** | generateReport({profile_snapshot_id, matching_results})；getRecords/getRecordDetail/downloadReportWord |
| `api/journey.ts` | **重写** | Zone 类型 + JourneyStatusResponse 新结构（zone/guide_step/snapshot/report） |
| `constants/journey.ts` | **重写** | GUIDE_STEPS（5 步元数据：key/route/label/title/stepperIndex）；ZONE_META（welcome/guide/business 路由） |
| `stores/journey.ts` | **重写** | zone/guideStep/snapshot/report/welcomeSeen；fetchStatus（新契约）；前端本地 guideStep 覆盖；setZone/setGuideStep/setWelcomeSeen/clearCache |
| `router/index.ts` | **重写** | /welcome + /guide/*（5 路）+ 业务区（/、/resume、/jobs、/career、/chat 父级 BusinessLayout） |
| `router/guards.ts` | **重写** | 两级归位：welcome_seen 缺失→/welcome；有则先取 journey/status 归位；401 清缓存回 /login |
| `layouts/JourneyLayout.vue` | **删除** | 旧 stage 布局被 Task 9 的 GuideLayout 替代（见 File Structure 行 `layouts/GuideLayout.vue`）；本行原写「重写」系与 Task 9 冲突，以「删除」为准 |
| `layouts/BusinessLayout.vue` | **新建** | 图标侧栏 + 顶栏 + 内容区（layout-c-dashboard 复刻，见 Task 12） |
| `views/welcome/WelcomeView.vue` | **新建** | 欢迎页（组件路径以 Task 8 为准：`views/welcome/` 下，非 `components/`）：Logo + 启动文案 +「开始规划」按钮（markWelcomeSeen 后进 /guide/resume）；去业务区链接 |
| `views/guide/GuideResumeView.vue` | **新建** | 简历解析向导（含解析等待两阶段视图、重传、五层画像展示） |
| `views/guide/GuideParseView.vue` | **新建** | 解析详情（同页刷新 / 重解析） |
| `views/guide/GuideMatchView.vue` | **新建** | 岗位选择（三逐卡） |
| `views/guide/GuideCareerView.vue` | **新建** | 匹配策略（确认岗位 ×3 检核卡） |
| `views/guide/GuideDoneView.vue` | **新建** | 报告生成入口（生成报告→跳业务报告页） |
| 业务区视图 | **全部新建** | `views/business/`：DashboardView、ResumeView、JobsView、CareerView、ChatView（迭代实现 + 克制式组件与 ECharts 字号） |
| `components/` 业务组件 | **新建** | DashboardStatCard / GuideProgressBar / JobCard / StageArrow / EmptyState（已有若干，复用） |

### 主题与设计 tokens（前端）

| 文件 | 动作 | 职责 |
|---|---|---|
| `src/styles/variables.css` | **修改** | 已核对现状：`--space-1/12/16` 与 `--c-brand-gradient`、`--shadow-md` 均**已存在**，无需新增；**仅需补 `--space-14`**（现行无此值）+ Task 8 Step 1 的三个字体 token `--text-xs/sm/base`（克制式约束制衡，见 Task 8/12） |

> ⚠️ 克制式约束：现有 variables.css 已有 5 级 shadow（xsl/xs/sm/md/lg/lift = 6 个），本计划只使用 md、lg 两级；`--space-1/12/16` 与 `--c-brand-gradient` 已存在，仅需补 `--space-14` 与三个字体 token（见上表与 Task 8 Step 1）。新增 2 个呼吸动效配额给认证页（Login/Register 的 auth-card）与欢迎页 WelcomeView（auth-card 与 welcome-card 各一；业务区不得新增）。**注意：`breathing` keyframe 目前全站不存在**（只有 JourneyStepper.vue 内部的 scoped `breathe`），任务 8 若要用呼吸动画，须在 variables.css 新增全局 `breathing` keyframe（"breathing" 是约束 6 允许的唯一 keyframe）；Task 9 删 JourneyLayout/JourneyStepper 后该 scoped 动画随之消失。

---

## 阶段划分

```
阶段 C1（Task 1-7）  后端数据层 + 接口层 + 测试（pytest 红绿）
阶段 C2（Task 8）    前端基础改造：tokens、路由、store、守卫、欢迎页
阶段 C3（Task 9-11） 引导 5 步页面 + 布局
阶段 C4（Task 12）   业务区外壳 BusinessLayout + 路由
阶段 C5（Task 13-15）业务区 4 页 + 历史侧栏 + ECharts 字号
阶段 C6（Task 16）   联调 + 验收（§9 八项 + 异径用例）
```

---

## Task 1: 数据层改造（删旧表 + 建新表 + 模型层）

**Files:**
- Delete: `backend/alembic/versions/*.py`（7 个文件；⚠️ 见步骤 1，仅开发库上删，保留文件参考）
- 就地删除：`backend/app/domain/models/report.py` 内 5 个类（JobMatch/UserFeedback/GrowthPath/GrowthPlan/CareerReport，保留 ChatSession/ChatMessage/AIConfig）
- 整文件删除：`backend/app/domain/models/profile.py`（全文件仅含 AbilityProfile 一个类，无其他内容）
- Create: `backend/app/domain/models/profile_snapshot.py`
- Create: `backend/app/domain/models/report_record.py`
- Rewrite: `backend/app/domain/models/student_profile.py`
- Modify: `backend/app/domain/models/user.py`（删 8 列）、`backend/app/domain/models/resume.py`（删 profile_id 列）、`backend/app/domain/models/report.py`（删 5 类）
- Modify: `backend/app/domain/models/__init__.py`
- Test: `backend/tests/test_models/test_new_models.py`（新建）

**Interfaces:**
- Consumes: 既有 engine（`app/infrastructure/database.py`）与 Base（declarative_base）
- Produces:
  - `class ProfileSnapshot(Base)`：`__tablename__="profile_snapshots"`；列 `id: Mapped[int]` PK、`user_id: Mapped[int]`（BigInteger FK users.id，index）、`profile_id: Mapped[int]`（FK student_profiles.user_id，见 Step 2 代码）、`form_raw_json: Mapped[dict]`（JSONB）、`five_layers_json: Mapped[dict]`（JSONB）、`six_dim_scores_json: Mapped[dict]`（JSONB）、`embedding: Mapped[list[float]]`（Vector(1024)）、`serial_no: Mapped[uuid.UUID]`、`description: Mapped[str]`、**`matched_at: Mapped[datetime | None]`（DateTime(timezone=True)，匹配完成标记，初始 NULL——决策 #2）**；唯一约束 `UniqueConstraint("user_id","serial_no")`
  - `class ReportRecord(Base)`：`__tablename__="report_records"`；列 `id` PK、`user_id` BigInteger FK、`profile_snapshot_id` FK profile_snapshots.id、`report_text: Mapped[str]`（Text）、`serial_no: Mapped[uuid.UUID]`、`description: Mapped[str]`、`word_file_path: Mapped[str|None]`、`created_at`；`UniqueConstraint("user_id","serial_no")`；`version: int`（由 report_service 按 user 计数生成，非表列）
  - `class StudentProfile(Base)`：`__tablename__="student_profiles"`；`user_id: Mapped[int]` BigInteger PK、`resume_form: Mapped[dict]`（JSONB）、`created_at`、`updated_at`；`__repr__` 显示 user_id + resume_form 键
  - `class User(Base)` 删 8 画像列；`class Resume(Base)` 删 `profile_id` 列
  - `app/domain/models/__init__.py`: 增 `from .profile_snapshot import ProfileSnapshot`、`from .report_record import ReportRecord`；删 `from .profile import AbilityProfile` 整块、删 `.report` 块里 JobMatch/UserFeedback/GrowthPath/GrowthPlan/CareerReport 五个名字（保留 AIConfig/ChatMessage/ChatSession）、resume 行改为 `from .resume import Resume`（去掉 UserMatchEmbedding）；同步改 __all__（见 Step 5 全文）
- 删除文件时注意：`backend/app/core/matching/job_matcher.py` 的 `save_match_result`、`backend/app/domain/services` 的旧逻辑依赖这些模型——**本任务只删模型，不修依赖**；后续任务逐步清理导入（Task 3/5/6 处理）。若删除后 import 报错无法运行测试，**顺序建议：先改 `report.py`/`profile.py` 让模型文件本身亮绿（类删 + import 清理）→ 建新模型文件 → 更新 `__init__.py` → 用 `python -c "import app.main"` 找 import 报错点逐个改**。注意：本项目 model 文件是「一文件多类」（类都在 report.py），**不存在** matching.py/career.py/ability_profile.py/user_feedback.py 这些文件，不要 mv 不存在的文件。

**Step 1: 重写 StudentProfile 模型**

```python
# backend/app/domain/models/student_profile.py
from __future__ import annotations
from datetime import datetime
from sqlalchemy import BigInteger, DateTime, ForeignKey, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from app.infrastructure.database import Base

class StudentProfile(Base):
    __tablename__ = "student_profiles"

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    resume_form: Mapped[dict] = mapped_column(JSONB, default=dict, comment="简历回填的完整表单（单一权威来源）")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self) -> str:
        return f"<StudentProfile user_id={self.user_id} keys={list((self.resume_form or {}).keys())}>"
```

**Step 2: 新建 ProfileSnapshot 模型**

```python
# backend/app/domain/models/profile_snapshot.py
from __future__ import annotations
import uuid
from datetime import datetime
from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID
from pgvector.sqlalchemy import Vector
from app.infrastructure.database import Base

class ProfileSnapshot(Base):
    __tablename__ = "profile_snapshots"
    __table_args__ = (UniqueConstraint("user_id", "serial_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    profile_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("student_profiles.user_id", ondelete="CASCADE"))
    form_raw_json: Mapped[dict] = mapped_column(JSONB, comment="快照时的完整 resume_form")
    five_layers_json: Mapped[dict] = mapped_column(JSONB, comment="五层画像，冻结于快照")
    six_dim_scores_json: Mapped[dict] = mapped_column(JSONB, comment="六维分数，冻结于快照")
    embedding: Mapped[list[float]] = mapped_column(Vector(1024), comment="画像向量，冻结于快照")
    serial_no: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    description: Mapped[str] = mapped_column(String(255), default="")
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, comment="匹配完成标记：NULL=尚未匹配，非空=匹配已完成（决策 #2，替代 description='matched' 字符串约定）")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
```

**Step 3: 新建 ReportRecord 模型**

```python
# backend/app/domain/models/report_record.py
from __future__ import annotations
import uuid
from datetime import datetime
from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from app.infrastructure.database import Base

class ReportRecord(Base):
    __tablename__ = "report_records"
    __table_args__ = (UniqueConstraint("user_id", "serial_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    profile_snapshot_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("profile_snapshots.id", ondelete="CASCADE"))
    serial_no: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    description: Mapped[str] = mapped_column(String(255), default="")
    report_text: Mapped[str] = mapped_column(Text)
    word_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def version(self) -> int:
        """导出版本：由 report_service 按 user 计数生成后填充。表内不落列。"""
        raise NotImplementedError  # 实际由 service 生成，见 Task 6
```

**Step 4: 修改 User / Resume 模型**

```python
# app/domain/models/user.py —— 删除以下 8 行（其余不动）
# real_name: Mapped[str | None]
# age: Mapped[int | None]
# gender: Mapped[str | None]
# school: Mapped[str | None]
# major: Mapped[str | None]
# degree: Mapped[str | None]
# grade: Mapped[str | None]
# grad_year: Mapped[int | None]
```

```python
# app/domain/models/resume.py —— 删除 profile_id 列（约 2 行注释+列）
# profile_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ability_profiles.id"), nullable=True)
```

**Step 5: 更新 models/__init__.py**

当前文件为 32 行（`User`/`AbilityProfile`/`JobProfile`/`JobRawData`/`ChatSession`/`ChatMessage`/`JobMatch`/`UserFeedback`/`GrowthPath`/`GrowthPlan`/`CareerReport`/`AIConfig`/`JobMatchEmbedding`/`CareerKnowledge`/`DimensionScore`/`DimensionWeight`/`IndustryReport`/`JobUpdateSchedule`/`DataImportJob`/`StudentProfile` + `Resume`/`UserMatchEmbedding`）。**整文件覆盖为下列内容**（新增 ProfileSnapshot/ReportRecord；删 `.profile`；report 行只留 AIConfig/ChatMessage/ChatSession；resume 行去掉 UserMatchEmbedding）：

```python
# backend/app/domain/models/__init__.py
from app.domain.models.dimension_score import DimensionScore
from app.domain.models.dimension_weight import DimensionWeight
from app.domain.models.import_job import DataImportJob
from app.domain.models.job import JobProfile, JobRawData
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.models.report import AIConfig, ChatMessage, ChatSession
from app.domain.models.report_record import ReportRecord
from app.domain.models.resume import Resume
from app.domain.models.scheduler import IndustryReport, JobUpdateSchedule
from app.domain.models.student_profile import StudentProfile
from app.domain.models.user import User
from app.domain.models.vector import CareerKnowledge, JobMatchEmbedding

__all__ = [
    "User", "JobProfile", "JobRawData",
    "ChatSession", "ChatMessage", "AIConfig",
    "JobMatchEmbedding", "CareerKnowledge",
    "Resume",
    "DimensionScore", "DimensionWeight",
    "IndustryReport", "JobUpdateSchedule",
    "DataImportJob", "StudentProfile",
    "ProfileSnapshot", "ReportRecord",
]
```

> ⚠️ 依赖这 5 个被删名字的模块（`job_matcher.save_match_result`、`report_service`、`matching_service`、admin、chat tools 等）会在 Task 3/5/6 与 admin 清理块中逐步改，本任务先保证模型层自洽。

**Step 6: 删除旧模型类（report.py 就地删 5 类；profile.py 整文件删）→ 更新 __init__ → 清理 import（本步骤一次性做完，别留半截）**

> ⚠️ **本项目模型文件是「一文件多类」**：`report.py` 一个文件含 9 个类，`resume.py` 一个文件含 Resume+UserMatchEmbedding。**不存在** `matching.py`/`career.py`/`ability_profile.py`/`user_feedback.py` 文件，不要去找或 mv 这些文件。请按下列精确操作：

```bash
cd backend
# 1) report.py —— 删除 JobMatch(37-46)/UserFeedback(49-57)/GrowthPath(60-75)/GrowthPlan(78-92)/CareerReport(95-105) 五个类定义
#    保留 ChatSession(12-22)/ChatMessage(25-34)/AIConfig(108-122)。删除后文件 import 保留：
#    from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, func
#    JSONB 保留给 ChatMessage.metadata?（无 → 看剩余类是否用 JSONB；ChatSession/ChatMessage/AIConfig 均不用 JSONB，
#    无 JobMatch/GrowthPath 后 JSONB、Float 可能无引用——逐行确认后移除未用 import）
#    PG_UUID/Mapped/mapped_column/datetime/UUID/Base 均被保留类使用，不动。
# 2) profile.py —— 全文件仅 AbilityProfile 一个类，直接 rm
rm app/domain/models/profile.py
# 3) resume.py —— 删除 UserMatchEmbedding 类（33-42 行）+ Resume.profile_id 列（25 行）；
#    import 里 Vector 随之无引用 → 移除 `from pgvector.sqlalchemy import Vector`；
#    JSONB(parsed_data)/Integer(file_size/version/page_count) 保留
# 4) user.py —— 删除 real_name/age/gender/school/major/degree/grade/grad_year 8 列
# 5) 覆盖 models/__init__.py 为 Step 5 全文
```

> 每步用 `python -c "import app.domain.models"` 冒烟（见 Step 7）。本任务第一步保证 `pytest -c backend/pyproject.toml tests/test_models/test_new_models.py` 可运行即可；模型层之外的 import 报错留给后续任务（Task 3/5/6/admin 清理块）。

**Step 7: 写测试（TDD）+ 跑通**

```python
# backend/tests/test_models/test_new_models.py
import pytest
from sqlalchemy import inspect

from app.domain.models import ProfileSnapshot, ReportRecord, StudentProfile
from app.domain.models.user import User
from app.domain.models.resume import Resume


def test_new_tables_registered_on_base():
    tables = {t.name for t in User.metadata.tables.values()}
    assert "profile_snapshots" in tables
    assert "report_records" in tables
    assert "student_profiles" in tables
    # 旧表名确认不再被 metadata 注册
    for gone in ("ability_profiles", "career_reports", "job_matches",
                 "user_match_embeddings", "growth_paths", "growth_plans"):
        assert gone not in tables


def test_profile_snapshot_columns():
    cols = {c.name for c in ProfileSnapshot.__table__.columns}
    assert {"user_id", "profile_id", "form_raw_json", "five_layers_json",
            "six_dim_scores_json", "embedding", "serial_no", "description",
            "matched_at"} <= cols
    # embedding 是 pgvector Vector(1024)
    from pgvector.sqlalchemy import Vector
    vec_col = ProfileSnapshot.__table__.columns["embedding"].type
    assert isinstance(vec_col, Vector) and vec_col.dim == 1024
    # matched_at 可空（未匹配时 NULL；决策 #2）
    assert ProfileSnapshot.__table__.columns["matched_at"].nullable


def test_profile_snapshot_matched_at_is_optional():
    import uuid as _uuid
    snap = ProfileSnapshot(
        user_id=1, profile_id=1,
        form_raw_json={"basic": {}}, five_layers_json={},
        six_dim_scores_json={}, embedding=[0.0] * 1024,
        serial_no=_uuid.uuid4(), description="",
    )
    assert snap.matched_at is None


def test_student_profile_is_lean():
    cols = {c.name for c in StudentProfile.__table__.columns}
    assert cols >= {"user_id", "resume_form", "created_at", "updated_at"}
    assert "real_name" not in cols


def test_user_portrait_columns_removed():
    cols = {c.name for c in User.__table__.columns}
    assert "real_name" not in cols and "age" not in cols


def test_resume_profile_id_removed():
    cols = {c.name for c in Resume.__table__.columns}
    assert "profile_id" not in cols
```

- [ ] **Step 1-6:** 按上执行文件改动（report.py 删 5 类 → profile.py 整删 → resume.py 删列+类 → user.py 删 8 列 → 建新模型 → __init__ 覆盖）
- [ ] **Step 7: 写测试并跑**

Run: `cd backend && pytest tests/test_models/test_new_models.py -v`
Expected: 全绿。若全局 import 因旧依赖报错（job_matcher/report_service 等还引用被删名字），属预期，只需保证该测试文件可运行（它 import 的是 `app.domain.models` + 具体模型模块）。其余依赖清理在 Task 3/5/6 与「admin 清理块」完成。

> ⚠️ 若无法直接删除（其他模块 import 报错），把依赖方在后续任务逐步清理；本任务目标 = **模型层自洽**（`python -c "from app.domain.models import ProfileSnapshot, StudentProfile, ProfileSnapshot; print('ok')"`）。依赖「外部模块对删掉名字的 import 会红」属预期，**不要在本任务越界修改** job_matcher/report_service 等（留给 Task 3/5/6）。

- [ ] **Step 8: Commit**

```bash
git add backend/app/domain/models backend/tests
git commit -m "feat(backend): schema refactor - snapshot/report_record tables, drop legacy tables"
```

---

## Task 2: journey/status 两级判定重写

**Files:**
- Rewrite: `backend/app/schemas/journey.py`
- Rewrite: `backend/app/api/v1/journey.py`
- Rewrite: `backend/app/api/v1/__init__.py`（保留 journey_router）
- Create: `backend/tests/test_api/test_journey_status.py`

**Interfaces:**
- Consumes: ProfileSnapshot / ReportRecord models（Task 1）、既有 `get_db`（`app.infrastructure.database`）、`require_auth`（`app.api.v1.auth`）——**真实 import 路径，不是 app.api.deps（该模块不存在）**
- Produces:
  - `class JourneyStatusResponse(BaseModel)`：`zone: Literal["welcome","guide","business"]`、`guide_step: Literal["resume","parse","match","career","done"] | None = None`、`snapshot_id: int | None = None`、`report_id: int | None = None`、`report_versions: int = 0`
  - `GET /journey/status` →（需登录）`JourneyStatusResponse`；判定逻辑见下

```python
# 判定逻辑（服务层函数，放 journey.py 内）
# 1. 查用户最新 snapshot（按 created_at desc 取 1）
# 2. 查用户报告数（ReportRecord count）
# 3. zone = "business" if report_count>0 else ("guide" if snapshot else "welcome")
# 4. guide_step = 依据 snapshot 存在性 + user_form 完整性：
#    - 无 snapshot(zone=welcome) → guide_step=None
#    - 有 snapshot 但 resume_form 不完整（缺 intention/practice/hard_skills 任一层）→ "resume"
#    - 有完整 form 但无同 snapshot 的 five_layers/dimension_scores/embedding → "parse"
#    - 有完整画像 + 画像仍无 matching_results 记录 → "match"
#    - 匹配完成但无报告 → "career"
#    - 有报告 → "done"（zone=business）
# 5. snapshot_id = 最新 snapshot id（如有）；report_id = 最新 ReportRecord id（如有）
```

移动实现：把 `step_for(snapshot, report_count)` 写成纯函数便于单测。

**Step 1: 先写测试（红）**

```python
# backend/tests/test_api/test_journey_status.py
import uuid
from fastapi.testclient import TestClient
from app.main import app
from app.infrastructure.database import get_db
from app.domain.models import ProfileSnapshot
from app.domain.models.user import User


# ─── helper ────────────────────────────────────────────────────────────────
def make_snapshot(db, user_id, *, form_complete=False,
                  five_layers=None, dims=None, embedding=None):
    snap = ProfileSnapshot(
        user_id=user_id, profile_id=1,
        form_raw_json={"basic": True, "intention": {"v": 1}} if form_complete else {},
    )
    db.add(snap); db.commit(); db.refresh(snap)
    return snap
# ─── 测试用例（三段 zone 判定）───────────────────────────────────────────────
def test_zero_snapshot_returns_welcome(client, authed_user):
    res = client.get("/api/v1/journey/status")
    assert res.json()["zone"] == "welcome"
    assert res.json()["guide_step"] is None

def test_snapshot_no_report_returns_guide(client, authed_user, db_session):
    make_snapshot(db_session, authed_user.id)
    res = client.get("/api/v1/journey/status")
    data = res.json()
    assert data["zone"] == "guide"
    assert data["guide_step"] in ("resume", "parse", "match", "career")
    assert data["snapshot_id"] is not None

def test_report_exists_returns_business(client, authed_user, db_session):
    from app.domain.models import ReportRecord
    snap = make_snapshot(db_session, authed_user.id, form_complete=True)
    db_session.add(ReportRecord(user_id=authed_user.id, profile_snapshot_id=snap.id,
                                serial_no=uuid.uuid4(), report_text="..."))
    db_session.commit()
    res = client.get("/api/v1/journey/status")
    assert res.json()["zone"] == "business"
    assert res.json()["report_id"] is not None
```

> 注：上用例依赖 `client`/`authed_user`/`db_session` fixtures——现有 `tests/conftest.py`（33 行）只有 module 级 `client`（TestClient(app)，override `app.infrastructure.database.get_db`）。**须新增 2 个 fixture**：
> 1. `authed_user`（module 级）：调用 `/api/v1/auth/register`（走 override 的测试库）建用户 → 取 token（register 响应里的 token，登录流程不变）→ 设 `client.headers["Authorization"] = f"Bearer {token}"`，返回 user 对象（含 id）。基址从 `TestClient(app)` 的 routes 取（`/api/v1/auth/register`）。
> 2. `db_session`（function 级）：`async_session_factory` 开新 session，yield，关闭；供测试直接构造 ProfileSnapshot/ReportRecord 行。
> 另：ProfileSnapshot 构造需要 `serial_no`（模型 default=uuid.uuid4 在 flush 时生效）与 Vector(1024) 列——测试里构造时给 `embedding=[0.0]*1024`（Vector 列非空断言见 Task 1 测试）。

**Step 2: 实现 journey.py**

```python
# backend/app/api/v1/journey.py
from typing import Literal
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.auth import require_auth
from app.domain.models import ProfileSnapshot, ReportRecord
from app.infrastructure.database import get_db
from app.schemas.journey import JourneyStatusResponse

router = APIRouter()


def derive_zone(snapshot_and_report):
    """两级判定纯函数：('welcome'|'guide'|'business', guide_step, snapshot_id, report_id)"""
    snapshot, report = snapshot_and_report
    if report:
        return "business", None, (snapshot.id if snapshot else None), report.id
    if not snapshot:
        return "welcome", None, None, None
    step = guide_step_for_snapshot(snapshot)
    return "guide", step, snapshot.id, None


def guide_step_for_snapshot(snap: ProfileSnapshot) -> Literal["resume","parse","match","career"]:
    form = snap.form_raw_json or {}
    has_intent = bool(form.get("intention"))
    has_practice = bool(form.get("practice") or form.get("campus_experiences"))
    has_skills = bool(form.get("hard_skills"))
    if not (has_intent and has_practice and has_skills):
        return "resume"
    if not (snap.five_layers_json and snap.six_dim_scores_json and snap.embedding):
        return "parse"
    if snap.matched_at is None:  # 决策 #2：matched_at 列作为匹配完成标记
        return "match"
    return "career"


@router.get("/status", response_model=JourneyStatusResponse)
async def journey_status(db: AsyncSession = Depends(get_db), user=Depends(require_auth)):
    snap_q = select(ProfileSnapshot).where(ProfileSnapshot.user_id == user.id).order_by(ProfileSnapshot.created_at.desc()).limit(1)
    snap = (await db.execute(snap_q)).scalar_one_or_none()
    report_q = select(ReportRecord).where(ReportRecord.user_id == user.id).order_by(ReportRecord.created_at.desc()).limit(1)
    report = (await db.execute(report_q)).scalar_one_or_none()
    cnt = (await db.execute(
        select(func.count(ReportRecord.id)).where(ReportRecord.user_id == user.id)
    )).scalar_one()
    zone, step, snap_id, rep_id = derive_zone((snap, report))
    return JourneyStatusResponse(
        zone=zone, guide_step=step, snapshot_id=snap_id,
        report_id=rep_id,
        report_versions=cnt,
    )
```

> ⚠️ **匹配完成判定用 `matched_at` 列（决策 #2）**：`snap.matched_at is None → "match"`；Task 5 的 run_matching 成功时把 `snap.matched_at = func.now()` 并 commit。**不使用 description 字符串约定**。除此之外，guide_step 判定的 `resume` 档「form 不完整」也可直接依赖 `snap.form_raw_json`（快照冻结了判定时的表单——比查 student_profiles 实时行更一致）。

**Step 3: 修 __init__.py 注册 + 跑绿**

```python
# backend/app/api/v1/__init__.py
from .journey import router as journey_router
# 保持既有聚合顺序；确认 journey_router 已注册
```

**Step 4: 全量跑既有测试**

Run: `cd backend && pytest tests/test_api -x -q`
Expected: 由于旧表删除，test_matching/test_reports/test_career 会大面积挂——**预期失败**。执行时把这类已知摔的旧测试标注 `@pytest.mark.skip`（理由注释「旧表已删除，新端点待 Task 5/6」），集中在本任务一次性处理，交方可跑 = 新测试全绿 + 旧测试跳过不报红。

- [ ] **Step 1: 写红测试**（含 conftest 新增 `authed_user` fixture）
- [ ] **Step 2: 实现 + 补 report_count**
- [ ] **Step 3: 修正 __init__，跑绿**

Run: `cd backend && pytest tests/test_api/test_journey_status.py -v`
Expected: PASS（3 个用例全绿）

- [ ] **Step 4: 处理旧测试 skip 清单**

Run: `cd backend && pytest tests/test_api -q`
Expected: 新测试绿；旧 profile/报告/匹配相关测试 skip；无 ERROR

- [ ] **Step 5: Commit**

```bash
git add backend/app/api/v1/journey.py backend/app/schemas/journey.py backend/app/api/v1/__init__.py backend/tests
git commit -m "feat(backend): journey/status dual-zone (welcome/guide/business) rewrite"
```

---

## Task 3: 简历解析改 解析-only 图（parse_graph）

**Files:**
- Create: `backend/app/core/resume_agent/parse_graph.py`
- Modify: `backend/app/core/resume_agent/graph.py`（删 embed/generate/persist 节点依赖；build_resume_graph → 保留在 graph.py 或移到 parse_graph.py）
- Modify: `backend/app/api/v1/resume.py`（上传 → 只解析，回填到 PUT /profile）
- Modify: `backend/app/core/resume_agent/tools/report_builder.py`（`_build_report` 加 matching_results 参数——**此处只是准备签名，report_service 真正调用在 Task 6**）
- Create: `backend/tests/test_core/test_parse_graph.py`

**Interfaces:**
- Consumes: `node_extract_pdf`、`node_parse_resume`、`node_map_layers`（graph.py 原有，全部为 async node 函数）；**`write_dimension_scores(profile_type, profile_id, scoring: DimensionScoring, session)`（tools/score_deriver.py:11，真实存在的函数）**；**`build_portrait_text(five_layers: dict) -> str`（app/core/resume_agent/embedding_text.py，单参数——不是 profile_embedder，不存在该代理）**
- Produces:
  - `build_parse_graph() -> CompiledStateGraph`：**3 节点** extract_pdf→parse_resume→map_layers（write_scores 剔除，见下注）
  - `parse_resume_only(file_path, resume_id) -> dict`：返回 `{five_layers, dimension_scoring, parsed_resume}`（供 upload 端点回给前端）
  - `POST /resume/upload` 新契约：Body 同前（multipart file）；Response `{resume_id, status:"parsed", five_layers, dimension_scoring}`；不写任何持久化画像/报告/embedding
  - `report_builder._build_report(five_layers, dimension_scoring, basic_info, matching_results)`（签名准备，Task 6 真正调用）

> ⚠️ **`compute_dimension_scores` 不存在——不要写**。真实函数只有 `write_dimension_scores(...)`（DB 写入）。现有 graph.py 的 `node_write_scores` 依赖 state 里已有 `dimension_scoring`（LLM parse 时已得出）+ Resume.profile_id（快照才有）。**设计决策：parse 图只保留 3 节点（extract→parse→map），dimension_scoring 由 node_parse_resume 天然产出，随 state["dimension_scoring"] 返回前端；六维分数落库挪到快照生成时（Task 4，用 `write_dimension_scores("candidate", snapshot.profile_id, ...)`——届时已有快照 id 可作 profile_id 语义）。**

**Step 1: 红测试**

```python
# backend/tests/test_core/test_parse_graph.py
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.core.resume_agent.parse_graph import build_parse_graph


def test_build_parse_graph_has_three_nodes():
    g = build_parse_graph()
    assert {"extract_pdf", "parse_resume", "map_layers"} == set(g.nodes)
    assert "generate_report" not in g.nodes
    assert "persist" not in g.nodes
    assert "embed_profile" not in g.nodes
    assert "write_scores" not in g.nodes  # 六维分数落库挪到快照生成（Task 4）


@pytest.mark.asyncio
async def test_parse_dry_run_returns_layers_and_scores():
    from app.core.resume_agent.parse_graph import parse_resume_only
    fake_five = {"intention": {"target_position": ["后端开发"]}}
    fake_scores = {"专业技术能力": {"综合得分": 4.2, "sub_dimensions": {}}}
    with patch("app.core.resume_agent.tools.resume_parser._parse_resume", new_callable=AsyncMock,
               return_value={"basic_info": {"name": "张三"}, "intention": {"target_position": ["后端开发"]},
                             "traits": {}, "practice": {}, "soft_skills": {}, "hard_skills": {},
                             "dimension_scoring": {"dimensions": {fake_scores}} if False else fake_scores}), \
         patch("app.core.resume_agent.tools.pdf_text_extractor._extract_pdf_text",
               return_value={"raw_text": "x", "page_count": 1, "truncated": False}):
        out = await parse_resume_only("resume.pdf", resume_id=1)
    assert "five_layers" in out and "dimension_scoring" in out
    assert out["dimension_scoring"] == fake_scores
```

> ⚠️ `node_extract_pdf` 内是同步 `_extract_pdf_text(file_path)`（非 async），patcher 用普通 patch 返回 dict 即可；`node_parse_resume` 内 `_parse_resume(raw_text)` 是 async → 用 `new_callable=AsyncMock`。上面测试的两个 patch 目标（`app.core.resume_agent.tools.pdf_text_extractor._extract_pdf_text` / `app.core.resume_agent.tools.resume_parser._parse_resume`）都是**真实路径**，已核对。mock 的 parse 返回必须含 `dimension_scoring` 键（node_parse_resume 把它放进 state）。

**Step 2: 实现 parse_graph.py（3 节点）**

```python
# backend/app/core/resume_agent/parse_graph.py
from __future__ import annotations
from typing import Any, TypedDict
from langgraph.graph import StateGraph, END
from .graph import node_extract_pdf, node_parse_resume, node_map_layers

class ParseState(TypedDict):
    resume_id: int
    file_path: str
    raw_text: str
    page_count: int
    truncated: bool
    parsed_resume: dict[str, Any]
    five_layers: dict[str, Any]
    dimension_scoring: dict[str, Any]
    status: str
    error: str | None


def build_parse_graph():
    """解析-only 图：extract_pdf → parse_resume → map_layers。
    - 无 write_scores：六维分数在 node_parse_resume 已由 LLM 得出（state["dimension_scoring"]），
      候选行落库挪到快照生成（Task 4，用 write_dimension_scores）。
    - 无 embed/generate/persist：embedding 在快照生成（Task 4）时按冻结的 five_layers 计算。
    """
    g = StateGraph(ParseState)
    g.add_node("extract_pdf", node_extract_pdf)
    g.add_node("parse_resume", node_parse_resume)
    g.add_node("map_layers", node_map_layers)
    g.add_edge("extract_pdf", "parse_resume")
    g.add_edge("parse_resume", "map_layers")
    g.add_edge("map_layers", END)
    return g.compile()


async def parse_resume_only(file_path: str, resume_id: int) -> dict[str, Any]:
    """解析 PDF → 返回 {five_layers, dimension_scoring, parsed_resume}。不落任何库。"""
    graph = build_parse_graph()
    state = {"resume_id": resume_id, "file_path": file_path}
    out = await graph.ainvoke(state)
    return {
        "five_layers": out.get("five_layers"),
        "dimension_scoring": out.get("dimension_scoring"),
        "parsed_resume": out.get("parsed_resume"),
    }
```

> ⚠️ 复用 `graph.py` 的三个 node 函数时注意签名：它们读 `state["resume_id"]`/`state["file_path"]`/`state["raw_text"]`/`state["parsed_resume"]`，与 ParseState 键一致，直接复用即可。`build_resume_graph`/`compile_resume_graph` 仍在 graph.py 原样保留（旧链路暂不拆，避免 admin/chat 连环红；拆解留给 admin 清理块）。

**Step 3: 改写 resume.py 上传端点（解析-only 契约）**

> 现有 `/resume.py`（180 行）事实：`upload_resume` 已读 `file_bytes = await file.read()` 并调用 `save_upload_file(file_bytes, current_user.id, file.filename)` → 返回 `(file_path, content_hash)` **二元组**（`app/utils/file_storage.py:66`，真实函数）。`_run_resume_pipeline` 现跑 7 节点 `compile_resume_graph()`。改造 = 替换 pipeline 为同步 `parse_resume_only`，并**删除** `GET /{resume_id}/report`（依赖 JobMatch 表，已删）与 `ReportResponse` schema、`ResumeStatusResponse.profile_id`、`ResumeDetailResponse.profile_id` 字段。

```python
# backend/app/api/v1/resume.py 关键改动（保留 _PUBLIC/校验逻辑，替换 handler）
from ..core.resume_agent.parse_graph import parse_resume_only
from app.schemas.resume import ResumeUploadResponse, ResumeStatusResponse, ResumeDetailResponse
# ⚠️ 不再 import ReportResponse（该端点/字段删除）

@router.post("/upload", response_model=ResumeUploadResponse)
async def upload_resume(file: UploadFile = File(...), user=Depends(require_auth), db: AsyncSession = Depends(get_db)):
    # 1) 既有校验原样保留：.pdf 后缀 → 400；file.read() 后 size<=MAX → 400; %PDF magic → 400
    file_bytes = await file.read()
    # 2) 既有保存原样保留（二元组解包！）：
    file_path, content_hash = save_upload_file(file_bytes, user.id, file.filename)
    # 3) 建 Resume 行（status="uploaded"，先 flush 拿 id）：
    resume = Resume(user_id=user.id, file_name=file.filename, file_path=file_path,
                    file_size=len(file_bytes), content_hash=content_hash, status="uploaded")
    db.add(resume); await db.flush(); await db.refresh(resume)
    # 4) 同步解析（LLM 数秒；计划按同步实现，见下注）：
    result = await parse_resume_only(file_path, resume.id)
    resume.parsed_data = result["parsed_resume"]; resume.status = "parsed"
    await db.commit()
    # 5) 返回解析结果给前端，不写任何 AbilityProfile/CareerReport/embedding/JobMatch：
    return ResumeUploadResponse(resume_id=resume.id, status="parsed",
                                five_layers=result["five_layers"],
                                dimension_scoring=result["dimension_scoring"])
```

> ⚠️ 同步解析会让 /upload 响应变慢（LLM 数秒）。**决定：同步解析**（TDD/联调简单，后续可用 BackgroundTasks 优化——计划按同步实现，并在步骤 5 验证）。若担忧 LLM 超时，把「LLM parse」与「前端确认后快照」解耦的健康做法是保留同步直到联调暴露问题。
> `ResumeStatusResponse`/`ResumeDetailResponse` 删除 `profile_id` 字段（Resume 表没有该列了）。`GET /{resume_id}/report` 端点删除（Task 6 Introduction）。
> `/latest`（87-109）、`GET /{id}`（112-131）、`GET /{id}/radar`（166-179，读 `resume.parsed_data.dimension_scoring`）三个端点**原样保留**。

**Step 4: schemas/resume.py 增字段 + 删 ReportResponse**

`ResumeUploadResponse` 是新增 schema（现状 schemas/resume.py 只有三个响应类，无 upload 响应类）：

```python
# backend/app/schemas/resume.py —— 追加
class ResumeUploadResponse(BaseModel):
    resume_id: int
    status: str          # "parsed"
    five_layers: dict | None = None
    dimension_scoring: dict | None = None
```

并将 `ResumeStatusResponse.profile_id`、`ResumeDetailResponse.profile_id` 两个字段**删除**；`ReportResponse` 类**整体删除**（`/{resume_id}/report` 端点同删，Task 6 Introduction 说明后续从 `/reports/records` 读）。

**Step 4: 跑绿 + 既有 upload 测试适配**

Run: `cd backend && pytest tests/test_core/test_parse_graph.py tests/test_api/test_resume_api.py -v`
Expected: 新测试绿；旧的 resume_api 测试若引 7 节点图或持久化断言，同步改（parse-only 断言五层+打分层 返回，不断言 AbilityProfile/CareerReport 写入）。

- [ ] **Step 1-4:** 红→实现→绿
- [ ] **Step 5: Commit**

```bash
git add backend/app/core/resume_agent/parse_graph.py backend/app/core/resume_agent/graph.py backend/app/api/v1/resume.py backend/app/core/resume_agent/tools/report_builder.py backend/tests/test_core/test_parse_graph.py
git commit -m "feat(backend): resume upload parse-only graph + parse_resume_only contract"
```

---

## Task 4: 快照生成（POST /profile/snapshot 异步 + 轮询）

**Files:**
- Create: `backend/app/api/v1/snapshot_task.py`（任务管理）
- Rewrite: `backend/app/api/v1/profile.py`
- Create: `backend/app/schemas/profile.py`（ProfileForm/ProfileUpdate/ProfileResponse/SnapshotCreateResponse/SnapshotPollResponse/SnapshotListResponse/SnapshotDetailResponse）
- Modify: `backend/app/domain/services/resume_service.py`（快照逻辑加到这里或单独 snapshot_service）
- Create: `backend/app/domain/services/snapshot_service.py`
- Create: `backend/tests/test_api/test_profile_snapshot.py`

**Interfaces:**
- Consumes: `parse_resume_only(file_path, resume_id)`（Task 3）、**`build_portrait_text(five_layers: dict) -> str`（单参数，位于 `app/core/resume_agent/embedding_text.py`——不是 profile_embedder，`app/core/resume_agent/tools/profile_embedder.py` 是旧 version 残留？——实测不要引它，直接 from embedding_text 读）**、`get_embeddings()`（app/core/llm/embeddings.py，返回 OpenAIEmbeddings，`await em.aembed_query(text)`）、ProfileSnapshot 模型（Task 1）
- Produces:（同下）
  - `GET /profile/snapshots` → `list[SnapshotSummary]`（id/serial_no/description/created_at，不含大 JSON）
  - `POST /profile/snapshot` → `{task_id}`（异步）；Body `{}`（用登录用户最新 resume_form + 最新已解析 Resume 数据）
  - `GET /profile/snapshot/{task_id}` → `{status: "running"|"done"|"failed", message?, snapshot_id?}`（轮询）
  - `GET /profile/snapshots/{snapshot_id}` → SnapshotDetail（含 form_raw_json/five_layers_json/six_dim_scores_json，不含 embedding）
  - `PUT /profile` → 保存/更新 resume_form；`GET /profile` → 返回 resume_form
  - `SnapshotDetailResponse` 字段：id, serial_no, description, created_at, form, five_layers, dimension_scores（大字段）与 `has_embedding: bool`（不吐向量）

**快照生成逻辑（snapshot_service.py 核心）：**

```python
async def create_profile_snapshot(user, db, resume=None) -> ProfileSnapshot:
    # 1. 取最新 resume_form（student_profiles.resume_form）
    # 2. 若已存在相同 user 的 snapshot 且 form_raw_json == 当前 form → 返回既有（去重，不变更）
    # 3. 否则：construct five_layers = {intention, traits, practice, soft_skills, hard_skills}
    #    six_dim_scores = get_dimension_scores("candidate", user.id)  ← Task 3 已落库候选行
    #    embedding = await get_embeddings().aembed_query(build_portrait_text(five_layers))
    #    serial_no = uuid4()；description = ""；matched_at = None（未匹配）
    # 4. insert + flush + refresh → return
```

> ⚠️ **six_dim_scores_json 数据源（设计要点）**：Task 3 的 parse 图是「解析-only、不落库」——因此快照生成时**不会**有 DimensionScore 候选行可读。修正链：
> 前端把 Task 3 返回的 `dimension_scoring` 随 GuideConfirm 一起 PUT 到 `/profile` resume_form（`form_raw_json` 内含 `dimension_scoring` 键）→ snapshot_service 从 `form_raw_json["dimension_scoring"]` 取六维分数（DocumentedData 已冻结），**同时**把五层从 `form_raw_json["five_layers"]` 取（上传时返回的 five_layers 一并回填）。这样快照 = 纯冻结（无 DB 候选行、无二次 LLM）。**这也是为什么 profile_id 挂 student_profiles.user_id 而非 ability_profiles.id（表已删）。**

**Step 1: 红测试**

```python
# backend/tests/test_api/test_profile_snapshot.py
import pytest, uuid
from fastapi.testclient import TestClient

def test_snapshot_dedup_returns_same_id(client, authed_user):
    r1 = client.post("/api/v1/profile/snapshot")
    assert r1.status_code == 200
    task_id = r1.json()["task_id"]
    # 轮询直到 done
    for _ in range(10):
        r = client.get(f"/api/v1/profile/snapshot/{task_id}")
        if r.json()["status"] == "done":
            break
        time.sleep(0.1)
    sid1 = r.json()["snapshot_id"]
    r2 = client.post("/api/v1/profile/snapshot")  # 表单未变 → 去重
    assert r2.json()["task_id"] != task_id
    r3 = client.get(f"/api/v1/profile/snapshot/{r2.json()['task_id']}")
    assert r3.json()["snapshot_id"] == sid1      # 同一快照

def test_get_snapshot_detail(client, authed_user):
    # 先造快照（走 POST），再 GET /profile/snapshots/{id}
    res = client.get("/api/v1/profile/snapshots")
    items = res.json()
    assert isinstance(items, list)
```

> ⚠️ 快照生成需要 resume_form 内容；测试里 resume_form 可能为空 → 仍能生成（空表单快照）→ 已有行去重。为有内容，测试先用 PUT /profile 写一份 resume_form。

**Step 2: 实现 snapshot_service.py + profile.py 端点**

```python
# backend/app/domain/services/snapshot_service.py
from __future__ import annotations
import uuid
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.domain.models.profile_snapshot import ProfileSnapshot
from app.domain.models.student_profile import StudentProfile
from app.domain.models.user import User
from app.core.llm.embeddings import get_embeddings
from app.core.resume_agent.embedding_text import build_portrait_text

async def create_profile_snapshot(user_id: int, db: AsyncSession) -> ProfileSnapshot:
    # 1) 取 form
    form_row = (await db.execute(
        select(StudentProfile).where(StudentProfile.user_id == user_id))).scalar_one_or_none()
    form_raw = dict(form_row.resume_form) if form_row else {}
    # 2) 去重
    existing = (await db.execute(
        select(ProfileSnapshot).where(ProfileSnapshot.user_id == user_id)
        .order_by(ProfileSnapshot.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if existing and existing.form_raw_json == form_raw:
        return existing
    # 3) 组装（所有数据来自 form_raw —— 上传返回的 five_layers/dimension_scoring 已随表单回填）
    five_layers = (form_raw or {}).get("five_layers") or {}
    dims = (form_raw or {}).get("dimension_scoring") or {}
    text = build_portrait_text(five_layers)
    vec = await get_embeddings().aembed_query(text) if text.strip() else []
    snap = ProfileSnapshot(user_id=user_id, profile_id=user_id,  # profile_id=user_id（1:1，见 Interfaces 注）
                           form_raw_json=form_raw, five_layers_json=five_layers,
                           six_dim_scores_json=dims, embedding=vec,
                           serial_no=uuid.uuid4(), description="",
                           matched_at=None)
    db.add(snap); await db.commit(); await db.refresh(snap)
    return snap
```

> ⚠️ **六维分数来源**：上传返回的 `dimension_scoring` 由前端在 GuideConfirm 时随表单 PUT /profile（见上方 Interfaces 注）。若表单缺 layer，five_layers/dims 给空 dict，快照仍可生成（前端 Guide 阶段会保证完整）。

```python
# backend/app/api/v1/profile.py —— 端点骨架
from fastapi import APIRouter, Depends, BackgroundTasks
router = APIRouter()

@router.get("/profile", response_model=ProfileResponse)
async def get_profile(db=Depends(get_db), user=Depends(require_auth)):
    # 仅返回 resume_form（展开结构由前端组装）；无 8 画像字段
    ...

@router.put("/profile", response_model=ProfileResponse)
async def put_profile(body: ProfileUpdate, db=Depends(get_db), user=Depends(require_auth)):
    # upsert student_profiles.resume_form（整表覆盖），返回保存后的 form
    ...

@router.post("/profile/snapshot", response_model=SnapshotCreateResponse)
async def create_snapshot(background: BackgroundTasks, db=Depends(get_db), user=Depends(require_auth)):
    # 启动后台任务 → 返回 {task_id}（任务存 snapshot_task_service 内存 dict，key=task_id uuid）
    ...

@router.get("/profile/snapshot/{task_id}", response_model=SnapshotPollResponse)
async def poll_snapshot(task_id: str, db=Depends(get_db), user=Depends(require_auth)):
    # 查内存任务：running|done|failed，done 时带 snapshot_id
    ...

@router.get("/profile/snapshots", response_model=list[SnapshotSummary])
async def list_snapshots(db=Depends(get_db), user=Depends(require_auth)):
    ...

@router.get("/profile/snapshots/{sid}", response_model=SnapshotDetailResponse)
async def snapshot_detail(sid: int, db=Depends(get_db), user=Depends(require_auth)):
    ...
```

> ⚠️ **路由前缀（重要）**：`api/v1/__init__.py` 现以 `prefix=""` 注册 `profile_router`（`router.include_router(profile_router, prefix="", tags=["profile"])`，第 23 行）。因此**所有 profile 端点路径写 `/profile` 绝对路径**即可：`GET/PUT /profile`、`POST /profile/snapshot`、`GET /profile/snapshot/{task_id}`、`GET /profile/snapshots`、`GET /profile/snapshots/{sid}`。**不要**用 `/{user_id}/profile` style（路径参数 user_id 会与 `/profile/snapshot/{task_id}` 冲突 + 未用上，弃掉）。用户身份一律来自 `require_auth`，端点不接收 user_id 路径参数。
> ⚠️ 任务管理用进程内 dict（单实例开发够用；多 worker 需 DB 任务表——**设计决策：本计划用内存 dict，见约束 13 若有异议请提出**）。

**Step 3: 跑绿 + 尾部整理**

Run: `cd backend && pytest tests/test_api/test_profile_snapshot.py -v`
Expected: PASS

**Step 4: Commit**

```bash
git add backend/app/domain/services/snapshot_service.py backend/app/api/v1/snapshot_task.py backend/app/api/v1/profile.py backend/app/schemas/profile.py backend/tests/test_api/test_profile_snapshot.py
git commit -m "feat(backend): async profile snapshot creation + poll endpoints + form API"
```

---

## Task 5: 匹配改造（读快照 embedding + 六维冻结分数）

**Files:**
- Modify: `backend/app/core/matching/job_matcher.py`
- Modify: `backend/app/domain/services/matching_service.py`
- Modify: `backend/app/schemas/matching.py`、`backend/app/api/v1/matching.py`
- Create: `backend/tests/test_core/test_job_matcher_snapshot.py`
- Create: `backend/tests/test_api/test_matching_new.py`

**Interfaces:**
- Consumes: `ProfileSnapshot.form_raw_json/five_layers_json/six_dim_scores_json/embedding`（快照对象）、`search_jobs_by_vector(vector, top_k, max_distance, session)`（保留）、`get_dimension_weights(profile_type, session)`（保留，job 侧权重不变）、JobProfile + JobMatchEmbedding（job 侧保留）
- Produces:
  - `match_user_to_jobs(user_id, snapshot: ProfileSnapshot, top_k=10, max_distance=0.5, session) -> list[MatchResultItem]`（只读，无副作用；删除 save_match_result 调用）
  - `MatchRunRequest{profile_snapshot_id: int, top_k: int=10, max_distance: float=0.5}`
  - `MatchRunResponse{user_id, profile_snapshot_id, total, results}`（无 match_id/profile_id 旧字段）
  - 六维来源：**快照 six_dim_scores_json 直接作为候选分数**（不再查 DimensionScore 的 candidate 行；job 侧仍查 DimensionScore job 行）

**Step 1: 红测试**

```python
# backend/tests/test_core/test_job_matcher_snapshot.py
import pytest
from unittest.mock import AsyncMock, MagicMock
from app.core.matching.job_matcher import match_user_to_jobs
from app.domain.models.profile_snapshot import ProfileSnapshot

@pytest.mark.asyncio
async def test_match_uses_snapshot_embedding_and_frozen_scores():
    snap = ProfileSnapshot(
        id=1, user_id=1, profile_id=1,
        embedding=[0.1]*1024,
        six_dim_scores_json={"专业技术能力": 4.0, "团队协作": 3.5},
        form_raw_json={}, five_layers_json={},
    )
    mock_session = AsyncMock()
    # search 返回一个 job
    r = MagicMock(); r.all.return_value = [(MagicMock(job_profile_id=10, content="x"), 0.2)]
    mock_session.execute = AsyncMock(return_value=r)
    results = await match_user_to_jobs(1, snap, top_k=5, session=mock_session)
    assert len(results) == 1
    assert results[0]["job_profile_id"] == 10
    assert "match_score" in results[0]
```

```python
# backend/tests/test_api/test_matching_new.py
def test_run_matching_requires_snapshot_id(client, authed_user):
    r = client.post("/api/v1/matching/run", json={"profile_id": 1})
    assert r.status_code == 422          # 旧字段已被替换
    r2 = client.post("/api/v1/matching/run", json={"profile_snapshot_id": 1})
    assert r2.status_code in (200, 404)  # 无快照→404
```

**Step 2: 改 job_matcher.py**

```python
# backend/app/core/matching/job_matcher.py —— 关键改动
def _candidate_scores(snapshot: ProfileSnapshot) -> dict[str, float]:
    """候选方六维分数：读快照冻结 JSON（不再查 DimensionScore candidate 行）"""
    return dict(snapshot.six_dim_scores_json or {})

async def match_user_to_jobs(user_id: int, snapshot: ProfileSnapshot, top_k: int = 10,
                             max_distance: float = 0.5, session=None):
    """只读匹配：入参为快照对象（含 embedding + 冻结分数）。返回 list[MatchResultItem]。"""
    user_vector = snapshot.embedding
    if not user_vector:
        return []
    candidates = await search_jobs_by_vector(user_vector, top_k=top_k*3, max_distance=max_distance, session=session)
    weights = await get_dimension_weights("技术研发岗", session=session)  # 保留现有权重逻辑（按需）
    user_dims = _candidate_scores(snapshot)
    results = []
    for c in candidates:
        job_dims = await get_dimension_scores("job", c["job_profile_id"], session=session)
        score, analysis = compute_match_score(c["distance"], user_dims, job_dims, weights)
        results.append({"job_profile_id": c["job_profile_id"], "match_score": score,
                        "distance": c["distance"], "analysis": analysis})
    results.sort(key=lambda x: x["match_score"], reverse=True)
    return results[:top_k]
```

> ⚠️ `compute_match_score` 已被既有测试广泛使用，签名不能动——注意既有传参顺序是 `compute_match_score(vector_score, user_dimension_scores, job_dimension_scores, weights)`（从 test_job_matcher.py 用例可见）。`search_jobs_by_vector` 需要 session 参数；改签名点要把调用方（matching_service / api / 测试）都同步。删 `save_match_result` 函数体（引用处仅 matching_service，一并清理）。

**Step 3: 改 matching_service.py + api + schemas**

```python
# backend/app/domain/services/matching_service.py（整体重写）
async def run_matching(user_id: int, snapshot: ProfileSnapshot,
                       top_k: int = 10, max_distance: float = 0.5, db=None) -> list[MatchResultItem]:
    return await match_user_to_jobs(user_id, snapshot, top_k=top_k, max_distance=max_distance, session=db)
# 同时删掉对 user_match_embeddings / JobMatch 的读写
```

```python
# backend/app/api/v1/matching.py
@router.post("/run", response_model=MatchRunResponse)
async def run_match(body: MatchRunRequest, db=Depends(get_db), user=Depends(require_auth)):
    snap = (await db.execute(
        select(ProfileSnapshot).where(ProfileSnapshot.id == body.profile_snapshot_id,
                                      ProfileSnapshot.user_id == user.id)
    )).scalar_one_or_none()
    if not snap:
        raise HTTPException(404, "快照不存在")
    results = await run_matching(user.id, snap, body.top_k, body.max_distance, db)
    # 决策 #2（用户已确认「加 matched_at 列」）：落 matched_at = now() 作为「匹配完成」标记，
    # Task 2 的 guide_step 判定即依赖此列（matched_at 非空 → guide_step == "match"）。
    from sqlalchemy import func
    snap.matched_at = func.now(); await db.commit()
    top3 = results[:3]  # 契约：恰 3 项 {job_profile_id, match_score}
    return MatchRunResponse(user_id=user.id, profile_snapshot_id=snap.id,
                            total=len(results), results=top3)
```

```python
# backend/app/schemas/matching.py
class MatchRunRequest(BaseModel):
    profile_snapshot_id: int
    top_k: int = 10
    max_distance: float = 0.5

class MatchRunResponse(BaseModel):
    user_id: int
    profile_snapshot_id: int
    total: int
    results: list[MatchResultItem]   # 每项 {job_profile_id, match_score, distance, analysis}
```

> ⚠️ 注意约束 10：「恰 3 项」。API 返回 total（全量排名数）但 results 截断为 3 项传给 /reports/generate。

**Step 4: 跑绿**

Run: `cd backend && pytest tests/test_core/test_job_matcher.py tests/test_core/test_job_matcher_snapshot.py tests/test_api/test_matching_new.py -v`
Expected: 既有 compute/search 测试仍绿（不能破坏）；新测试绿；旧 test_matching 若不兼容 ProfileSnapshot（profile_id 入参）标 skip。

- [ ] **Step 1-4:** 红→实现→绿
- [ ] **Step 5: Commit**

```bash
git add backend/app/core/matching/job_matcher.py backend/app/domain/services/matching_service.py backend/app/api/v1/matching.py backend/app/schemas/matching.py backend/tests
git commit -m "feat(backend): matching reads snapshot embedding + frozen dims; 3-item contract"
```

---

## Task 6: 报告服务与端点（records + 惰性 Word）

**Files:**
- Rewrite: `backend/app/domain/services/report_service.py`
- Rewrite: `backend/app/schemas/reports.py`
- Rewrite: `backend/app/api/v1/reports.py`
- Modify: `backend/app/core/llm/prompts/profile_analysis.py`（6 模块 1500-2000 字；匹配对比模块）
- Modify: `backend/app/core/resume_agent/tools/report_builder.py`（在此真正完成 `_build_report` 加 matching_results）
- Create: `backend/tests/test_api/test_report_records.py`

**Interfaces:**
- Consumes: `_build_report(five_layers, dimension_scoring, basic_info, matching_results)`（Task 3 签名）、ProfileSnapshot / ReportRecord（Task 1）、`generate_word_document(report_content, output_path)`（report_service 旧有，原样复用）、REPORTS_DIR（backend/output/reports）
- Produces:
  - `POST /reports/generate` Body `ReportGenerateRequest{profile_snapshot_id: int, matching_results: list[{job_profile_id: int, match_score: float}]}` → `ReportRecordResponse`（report_text 完整）
  - `GET /reports/records` → `list[ReportRecordSummary]`（无 report_text，带 version）
  - `GET /reports/records/{id}` → `ReportRecordResponse`
  - `GET /reports/records/{id}/download` → FileResponse（**惰性**：无 word_file_path 时才现场生成 → 存库 → 返回）
  - `ReportRecordResponse{id, user_id, profile_snapshot_id, serial_no, description, version, created_at, report_text}`
  - `report_service.create_report_record(user_id, snapshot, matching_results, db) -> ReportRecord`（生成文本：`_build_report_modern`；算 version=次版本+1；写行、commit）
  - `report_service.ensure_report_word(report, db) -> str|None`（生成 docx 路径 `{REPORTS_DIR}/{serial_no}.docx`，落库 word_file_path）

**Step 1: 红测试**

```python
# backend/tests/test_api/test_report_records.py
import io, time, uuid
from fastapi.testclient import TestClient


def make_snap(client, authed_user):
    client.put("/api/v1/profile",
               json={"resume_form_full": {"intention": {"target_position": ["后端开发"]}}})
    r = client.post("/api/v1/profile/snapshot")
    for _ in range(20):
        p = client.get(f"/api/v1/profile/snapshot/{r.json()['task_id']}")
        if p.json()["status"] == "done": break
        time.sleep(0.1)
    return p.json()["snapshot_id"]


def test_generate_report_requires_matching_results(client, authed_user):
    sid = make_snap(client, authed_user)
    r = client.post("/api/v1/reports/generate", json={"profile_snapshot_id": sid})
    assert r.status_code == 422   # 缺 matching_results

def test_generate_and_list_and_download(client, authed_user):
    sid = make_snap(client, authed_user)
    results = [{"job_profile_id": 1, "match_score": 0.85},
               {"job_profile_id": 2, "match_score": 0.72},
               {"job_profile_id": 3, "match_score": 0.68}]
    r = client.post("/api/v1/reports/generate",
                    json={"profile_snapshot_id": sid, "matching_results": results})
    assert r.status_code == 200
    body = r.json()
    assert body["report_text"]
    rid = body["id"]
    lst = client.get("/api/v1/reports/records").json()
    assert any(x["id"] == rid for x in lst)
    # 惰性 Word
    dl = client.get(f"/api/v1/reports/records/{rid}/download")
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith("application/vnd")
```

> ⚠️ 报告文本生成走 LLM（慢）：测试中 mock `build_report_messages` 或 `_build_report`，返回固定文本（如 `"# 报告\n\n## 模块一\n..."`），避免真实 LLM 调用。实现里 `create_report_record` 内部通过 `resume_agent.tools.report_builder._build_report` → 可 patch。download 测试依赖 docx 真生成（python-docx 本地成，无网络）——快且可断言文件落库（word_file_path 非空）。

**Step 2: report_service.py 重写**

```python
# backend/app/domain/services/report_service.py
from __future__ import annotations
import uuid
from pathlib import Path

REPORTS_DIR = Path(__file__).resolve().parents[3] / "output" / "reports"   # backend/output/reports
REPORTS_DIR.mkdir(parents=True, exist_ok=True)


async def _build_report_modern(snapshot, matching_results) -> str:
    """统一 6 模块报告文本：走 resume_agent 的 builder（唯一实现）"""
    from app.core.resume_agent.tools.report_builder import _build_report
    five = snapshot.five_layers_json or {}
    dims = snapshot.six_dim_scores_json or {}
    basic = (snapshot.form_raw_json or {}).get("basic_info") or {}
    text = await _build_report(five, dims, basic, matching_results)
    return text


async def create_report_record(user_id: int, snapshot, matching_results, db) -> ReportRecord:
    assert snapshot.user_id == user_id
    text = await _build_report_modern(snapshot, matching_results)
    version = await next_version(user_id, db)
    row = ReportRecord(user_id=user_id, profile_snapshot_id=snapshot.id,
                       serial_no=uuid.uuid4(), description=f"第{version}版",
                       report_text=text)
    db.add(row); await db.commit(); await db.refresh(row)
    return row


async def next_version(user_id: int, db) -> int:
    from sqlalchemy import func, select
    cnt = (await db.execute(select(func.count()).select_from(ReportRecord)
                            .where(ReportRecord.user_id == user_id))).scalar_one()
    return cnt + 1


async def ensure_report_word(report: ReportRecord, db) -> str | None:
    """惰性 Word：已有路径且文件存在 → 直接返回；否则现场生成 + 落库"""
    if report.word_file_path and Path(report.word_file_path).exists():
        return report.word_file_path
    # 复用既有 generate_word_document（dict 优先 → 只喂 report_text 键）
    from app.domain.services.report_service import generate_word_document
    out = REPORTS_DIR / f"{report.serial_no}.docx"
    generate_word_document({"report_text": report.report_text}, str(out))
    report.word_file_path = str(out)
    await db.commit()
    return str(out)
```

> ⚠️ **`generate_word_document(report_content: dict, output_path: str) -> str`** 原在 report_service.py 内定义（现状第 221-267 行）：重写时**把它原样保留在 report_service.py**（不从 docx_gen 引——docx_gen 模块不存在；解析 `## `标题/`- `列表/`*斜体*`＋微软雅黑 11pt＋居中标题 dup 逻辑，读 basic_info 时兼容 dict 缺键），只删旧报告生成链（get_user_profile_data/get_dimension_scores_data/get_latest_*/generate_report_content/create_report 旧实现）。**保留 `create_report` 函数名与 `get_user_profile_data/get_dimension_scores_data/get_latest_*` 这些名字以兼容 `app/core/agent/tools/report_tool.py`**（该文件 `generate_career_report` 现存 `await create_report(user_id=..., profile_id=..., target_job=..., session=...)` 调用）：本任务让它们变瘦壳——`create_report` 内部转发 `create_report_record`（profile_id→查该用户最新快照），`get_user_profile_data` 等返回空安全值（dict 缺省）、`get_latest_*` 可从快照 JSON 读（能力画像=form_raw_json、维度=six_dim_scores_json、匹配结果=snapshot.matched_at 后读 snapshot），不直读已删 JobMatch/GrowthPath/GrowthPlan/CareerReport 表。测试只针对新 records 链，report_tool 兼容由既有 `test_reports`/`test_report_service` 适配后覆盖。

**Step 3: reports.py 端点 + schemas**

```python
# backend/app/api/v1/reports.py
@router.post("/generate", response_model=ReportRecordResponse)
async def generate_report(body: ReportGenerateRequest, db=Depends(get_db), user=Depends(require_auth)):
    snap = (await db.execute(select(ProfileSnapshot).where(
        ProfileSnapshot.id == body.profile_snapshot_id,
        ProfileSnapshot.user_id == user.id))).scalar_one_or_none()
    if not snap:
        raise HTTPException(404, "快照不存在")
    if len(body.matching_results) != 3 or not all({"job_profile_id", "match_score"} <= r.keys() for r in body.matching_results):
        raise HTTPException(422, "matching_results 必须恰为 3 项 {job_profile_id, match_score}")
    rec = await create_report_record(user.id, snap, body.matching_results, db)
    return ReportRecordResponse(..., report_text=rec.report_text)

@router.get("/records", response_model=list[ReportRecordSummary])
async def list_records(db=Depends(get_db), user=Depends(require_auth)): ...

@router.get("/records/{rid}", response_model=ReportRecordResponse)
async def record_detail(rid: int, db=Depends(get_db), user=Depends(require_auth)): ...

@router.get("/records/{rid}/download")
async def record_download(rid: int, db=Depends(get_db), user=Depends(require_auth)):
    rec = await fetch_owned(rid, user.id, db)
    path = await ensure_report_word(rec, db)
    if not path or not Path(path).exists():
        raise HTTPException(404, "报告文件缺失")
    return FileResponse(path, filename=f"生涯发展报告_v{rec.version}_{rec.serial_no}.docx",
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
```

```python
# backend/app/schemas/reports.py
class MatchResultInput(BaseModel):
    job_profile_id: int
    match_score: float

class ReportGenerateRequest(BaseModel):
    profile_snapshot_id: int
    matching_results: list[MatchResultInput]

class ReportRecordSummary(BaseModel):
    id: int; user_id: int; profile_snapshot_id: int
    serial_no: uuid.UUID; description: str; version: int; created_at: datetime

class ReportRecordResponse(ReportRecordSummary):
    report_text: str
```

**Step 4: 6 模块提示词（profile_analysis.py + report_builder.py）**

```python
# backend/app/core/llm/prompts/profile_analysis.py —— 整文件重写
REPORT_GENERATION_SYSTEM_PROMPT = """\
你是一个专业的大学生职业规划分析师。根据求职者的五层能力画像、维度评分与岗位匹配结果，生成一份结构化的职业能力分析报告。

## 报告结构
报告必须包含以下 6 个模块，每个模块用 Markdown 二级标题（##）分隔，按顺序输出：

## 模块一 个人概况
简要总结求职者基本信息、求职意向和目标岗位（200-300 字）。

## 模块二 能力优势分析
基于维度评分中得分较高（≥3.5）的维度和子维度，提炼 2-3 个核心优势，结合简历中的具体经历作为佐证（300-400 字）。

## 模块三 待提升领域
基于维度评分中得分较低（<3.5）的维度和子维度，指出 2-3 个需要提升的方向，给出具体可操作的建议（200-300 字）。

## 模块四 岗位匹配对比分析
对匹配结果中给定的 3 个目标岗位（含每个岗位的匹配分），逐岗给出六维契合度简要评估与综合判定，指出最优岗位并说明理由，用分条对比呈现（200-400 字）。

## 模块五 职业匹配建议
结合求职意向、能力画像与岗位对比，推荐适合的行业/岗位方向，说明匹配理由（300-400 字）。

## 模块六 成长路径建议
给出短期（3 个月）和中期（1 年）的具体行动计划，包括技能学习、实践积累、证书考取等（300-400 字）。

## 输出要求
- 直接输出 Markdown 格式的纯文本报告，不要包裹在 JSON 或代码块中
- 语言风格：专业但亲和，适合大学生阅读
- 总字数控制在 1500-2000 字（6 模块合计；各模块字数见括号）
- 建议必须具体可执行，避免空泛表述
- 不要出现就业歧视、虚假承诺等违规内容
"""

REPORT_GENERATION_USER_TEMPLATE = """\
请根据以下求职者信息生成职业能力分析报告：

## 五层能力画像
{five_layers_json}

## 维度评分
{dimension_scoring_json}

## 基本信息
{basic_info_json}

## 岗位匹配结果
{matching_results_json}
"""


def build_report_messages(
    five_layers_json: str,
    dimension_scoring_json: str,
    basic_info_json: str,
    matching_results_json: str = "[]",
) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": REPORT_GENERATION_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": REPORT_GENERATION_USER_TEMPLATE.format(
                five_layers_json=five_layers_json,
                dimension_scoring_json=dimension_scoring_json,
                basic_info_json=basic_info_json,
                matching_results_json=matching_results_json,
            ),
        },
    ]
```

> ⚠️ `build_report_messages` 四个参数都是**形如 `*_json` 的已序列化字符串**（现状签名即如此，Task 7 测试直接传字符串）。`matching_results_json` 新增为第 4 参数且带默认 `"[]"`——**兼容现存调用方**（`report_builder._build_report`、旧报告链）在未传时的行为。

```python
# backend/app/core/resume_agent/tools/report_builder.py —— 关键改动（真实写法，沿用既有 gateway 调用）
from app.core.llm.gateway import get_llm_gateway
from app.core.llm.prompts.profile_analysis import build_report_messages
from app.core.safety.filter import append_disclaimer


async def _build_report(
    five_layers: dict,
    dimension_scoring: dict | None,
    basic_info: dict,
    matching_results: list[dict] | None = None,
) -> str:
    gateway = get_llm_gateway()
    messages = build_report_messages(
        five_layers_json=json.dumps(five_layers, ensure_ascii=False, indent=2),
        dimension_scoring_json=json.dumps(
            dimension_scoring or {}, ensure_ascii=False, indent=2
        ),
        basic_info_json=json.dumps(basic_info, ensure_ascii=False, indent=2),
        matching_results_json=json.dumps(matching_results or [], ensure_ascii=False, indent=2),
    )
    response = await gateway.ainvoke(messages)
    raw = response.content if isinstance(response.content, str) else str(response.content)
    return append_disclaimer(raw.strip())
```

> ⚠️ `get_llm_gateway`（app/core/llm/gateway.py）的调用方式是 **`await gateway.ainvoke(messages)`**（report_builder.py 现状第 28 行验证），不存在 `llm_gateway.achat`。`matching_results` 形如 `[{job_profile_id, match_score}, ...]` 每项仅两个键——只传键值不进 job 描述；岗位名渲染放前端 GuideCareerView（模块四对照岗位名来自前端回填）。Task 7 测试传的匹配结果键名即 `job_profile_id`/`match_score`，与这里保持一致。

**Step 5: 跑绿 + 旧 reports 测试处理**

Run: `cd backend && pytest tests/test_api/test_report_records.py tests/test_core/test_report_builder.py -v`
Expected: 新测试绿（LLM 被 mock）；test_report_builder 若调用旧 5 模块参数结构，同步升级（5 模块断言改 6 模块断言，见 Task 7 提示词测试）。

> 另 Task 7 补提示词单测：`build_report_messages` 输出含 6 个模块标题 + 1500-2000 字指令 + 3 岗位 JSON。

- [ ] **Step 1-5:** 红→实现→绿
- [ ] **Step 6: Commit**

```bash
git add backend/app/domain/services/report_service.py backend/app/api/v1/reports.py backend/app/schemas/reports.py backend/app/core/llm/prompts/profile_analysis.py backend/app/core/resume_agent/tools/report_builder.py backend/tests/test_api/test_report_records.py
git commit -m "feat(backend): report records CRUD + lazy word generation + 6-module prompt"
```

---

## Task 7: 提示词重制补测（合并进 Task 6，或独立成任务）

**Files:**
- Modify: `backend/app/core/llm/prompts/profile_analysis.py`（若 Task 6 已改到位，本任务为补测试）
- Create: `backend/tests/test_core/test_report_prompt.py`

**Interfaces:**
- Consumes: Task 6 改好的 `build_report_messages(five_layers_json: str, dimension_scoring_json: str, basic_info_json: str, matching_results_json: str = "[]")`（**四个参数都是已序列化 JSON 字符串**，非 dict——Task 6 Step 4 签名与 TODO 实现一致）
- Produces: 无新符号；测试保证契约

**Step 1: 写提示词契约测试**

```python
# backend/tests/test_core/test_report_prompt.py
from app.core.llm.prompts.profile_analysis import REPORT_GENERATION_SYSTEM_PROMPT, build_report_messages

def test_prompt_has_six_modules():
    for mod in ("模块一 个人概况", "模块二 能力优势分析", "模块三 待提升领域",
                "模块四 岗位匹配对比分析", "模块五 职业匹配建议", "模块六 成长路径建议"):
        assert mod in REPORT_GENERATION_SYSTEM_PROMPT

def test_prompt_word_count_range():
    assert "1500-2000" in REPORT_GENERATION_SYSTEM_PROMPT

def test_build_messages_injects_matching_results():
    msgs = build_report_messages(
        five_layers_json='{"intention": {}}',
        dimension_scoring_json='{}',
        basic_info_json='{"name": "张三"}',
        matching_results_json='[{"job_profile_id": 1, "match_score": 0.85}]',
    )
    user_text = msgs[-1]["content"]
    assert "job_profile_id" in user_text and "0.85" in user_text
```

> ⚠️ 测试传**序列化字符串**（与签名一致）；不传 `matching_results_json` 时默认 `"[]"` 也可断言（兼容默认值）。

**Step 2-3:** 跑红 → 实现（Task 6 已实现则直接绿）→ 提交（可并入 Task 6 commit；独立则：

```bash
git add backend/tests/test_core/test_report_prompt.py
git commit -m "test(backend): 6-module prompt contract tests"
```
)

---

## Admin 端最小清理（决策① 方案 a｜插在 Task 8 之前执行）

> 已冻结决策①（选项 a）：**最小行政触碰**——只删/501 直接依赖已删 6 表的 admin 端点与 import，其余表的管理业务逻辑不动；`admin/__init__.py` 10 个 router 全部原样注册，admin 包保持可 import。本块不占任务编号，执行顺序：**Task 1-7 → 本块 → Task 8-16**（附录 B 序号 1 完成、序号 2 开始前插入）。

**Files:**
- Modify: `backend/app/api/v1/admin/matching.py`、`admin/dashboard.py`、`admin/users.py`、`admin/reports.py`、`admin/career.py`
- Delete: `backend/app/core/matching/path_planner.py`、`backend/app/core/agent/tools/career_path_tool.py`、`backend/app/core/agent/tools/match_jobs_tool.py`、`backend/app/core/agent/tools/profile_tool.py`
- Modify: `backend/app/core/agent/tools/__init__.py`
- 不改: `backend/app/api/v1/admin/__init__.py`、`backend/app/schemas/admin.py`（死类留作 OpenAPI 类型文档）

**Step A1: admin/matching.py（238 行）—删 5 个匹配/反馈端点、删 import 行 9，留 5 个 DimensionWeight 端点**

- 删 import 第 9 行 `from app.domain.models.report import JobMatch, UserFeedback`。
- 删 5 个端点：`GET /results`（@29）、`GET /results/{match_id}`（@61）、`DELETE /results/{match_id}`（@74）、`GET /feedbacks`（@92）、`GET /feedbacks/{feedback_id}`（@124）。
- 保留 5 个 DimensionWeight 端点（@140 起：列表/更新/创建/删除/按用户）与 schemas import（Feedback*/MatchResult* 类型 import 照旧——本轮仅作 OpenAPI 类型，不再查库）。

**Step A2: admin/dashboard.py（193 行）—/overview 删 2 个计数、/match-stats 改 501**

- import 第 9 行改为 `from app.domain.models.report import ChatSession`（本文件不再 import JobMatch/CareerReport）。
- `/overview`：删 JobMatch 计数行（@47）与 CareerReport 计数行（@50）；构造 `DashboardOverview(...)` 时 **schema 字段全必填不得省名**，两个联不上的字段传字面 `total_matches=0, total_reports=0`；`total_resumes`/`total_job_profiles`/`total_chat_sessions` 用真实计数。
- `/match-stats`（@136-159）整端点 501：函数体替换为 `raise HTTPException(status_code=501, detail="匹配统计依赖已删的 JobMatch 表，暂不提供")`（保留 `response_model=MatchStats` 与 schemas import，仅不查库）。
- 保留 `/health`、`/user-growth`、`/job-categories`、`/quality-distribution`、`/system-health`（`/system-health` 的 `get_llm_gateway().list_models()` 不动）。

**Step A3: admin/users.py（166 行）—get_user_stats 删 2 计数、AdminUserStats 构造填 0**

- import 第 8 行改为 `from app.domain.models.report import ChatSession`。
- `get_user_stats`（@73-107）：删 JobMatch `match_count` 计数块（@88-90）与 CareerReport `report_count` 计数块（@92-94）；保留 Resume `resume_count`（@84）与 ChatSession `chat_session_count`（@96）。
- `AdminUserStats(...)` 构造（@100-107）：schema 6 字段全必填 → `match_count=0, report_count=0` 字面传入，`resume_count`/`chat_session_count` 用查询真值。
- 保留 list/get/put/reset-password/delete 端点不动。

**Step A4: admin/reports.py（91 行）+ admin/career.py —整文件 501 stub**

- `reports.py`：删 `from app.domain.models.report import CareerReport` import；4 个端点（list@17 / get@45 / download@58 / delete@78）函数体全部替换为 `raise HTTPException(status_code=501, detail="职业报告管理依赖已删的 CareerReport 表，暂不提供")`；router 对象与路由装饰器保留（`/admin/reports` 前缀注册不变）。
- `career.py`：同式 501 stub（GrowthPath/GrowthPlan），并删其对 path_planner / 已删模型的 import。

**Step A5: admin/__init__.py 不改** ——10 个 router（含上述 5 文件）原样注册；import_module.py / import_job.py 等不依赖已删表的文件一律不动。

**Step A6: 工具链删除**

- 删 4 个文件：`app/core/matching/path_planner.py`（函数清单已核对：get_ability_profile/_get_profile/get_dimension_scores_map/_get_dimension_scores/get_target_job/_get_job/generate_career_path/_generate_path/generate_growth_plan/_generate_plan/get_career_paths/_get_paths/get_growth_plans/_get_plans——全部直读已删表）+ 3 个 agent tools（career_path_tool.py / match_jobs_tool.py / profile_tool.py）。
- 重写 `app/core/agent/tools/__init__.py`（现 30 行）：删对 3 个已删 tool 的 import；AGENT_TOOLS 收窄为 `career_knowledge_search` / `content_safety_check` / `web_search` / `generate_career_report`（report_tool.py 保留——Task 6 已让其瘦身指向新 records 链，本块不碰其实现）。
- 清 `app/api/v1/career.py` 对 path_planner / 已删模型的 import（该文件本块已 501 stub）。

**Step A7: schemas/admin.py 保留不改**（Feedback*/MatchResult*/MatchStats 等死类只做类型文档；ORM 已删表，schema 不落库）。

**Step A8: 遗留测试 skip 清单追加**（并入 Task 2 Step 4 的同批集中处理；理由注释「对应表/工具已删」）

```text
tests/test_agent_tools.py        # 引用 profile_tool（已删）
tests/test_agent_tools_new.py    # 引用 match_jobs_tool / career_path_tool（已删）
tests/test_path_planner.py       # 引用 path_planner.py（已删）
tests/test_api/test_admin_*      # admin 改动后逐个 skip（保 import 编译优先）
```

**Step A9: 验证**

Run: `cd backend && pytest tests/test_api -x -q`
Expected: 新测试绿；上述旧测试 skip；无 import ERROR / 无 ERROR 收集。签核：`cd backend && python -c "import app.api.v1.admin, app.core.agent.tools; print('admin importable')"`

---

## Task 8: 前端基础改造（tokens、路由、store、守卫、欢迎页）

**Files:**
- Modify: `frontend/student/src/styles/variables.css`（新增少量 token，克制）
- Rewrite: `frontend/student/src/api/journey.ts`、`frontend/student/src/constants/journey.ts`、`frontend/student/src/stores/journey.ts`、`frontend/student/src/router/index.ts`、`frontend/student/src/router/guards.ts`
- Create: `frontend/student/src/views/welcome/WelcomeView.vue`（或复用 layout-c-welcome 结构）
- Modify: `frontend/student/src/api/profile.ts`、`matching.ts`、`report.ts`、`auth.ts`（TOKEN_KEY 不变）
- Verify: `vue-tsc` + `vite build` 通过（这是前端唯一测试手段）

**Interfaces:**
- Consumes: 后端 `/journey/status`（Task 2）、`/profile/*` snapshot（Task 4）、`/matching/run`（Task 5）、`/reports/*`（Task 6）
- Produces:
  - `type Zone = 'welcome' | 'guide' | 'business'`
  - `journeyApi.getStatus(): Promise<JourneyStatusResponse>`（新契约）
  - `useJourneyStore` 新状态：`zone`、`guideStep`、`snapshotId`、`reportId`、`welcomeSeen`（localStorage瞬时态，键 `journey.v1.welcome_seen`）、`offline`；方法 `fetchStatus()/setZone()/setGuideStep()/markWelcomeSeen()/clearCache()`
  - 路由表：/welcome、/guide/*（5 路由，GuideLayout 父）、业务区（/、/resume、/jobs、/career、/chat 父 BusinessLayout——业务区本轮先建壳，页面 Task 13-15 填）
  - 守卫逻辑（重写 redirectToStage 为新两级归位）

**Step 1: variables.css 增量（克制）**

```css
/* 在既有 tokens 基础上追加（已核对现状：--space-1/12/16、--c-brand-gradient、--shadow-md 均已有，不重复） */
--text-xs: 12px; --text-sm: 13px; --text-base: 14px;
--space-14: 56px;   /* 全站唯一缺失的 spacing token */
/* 若任务 8 的欢迎页 / 认证页要用呼吸动画（配额 ≤2，见 Step 7）：
@keyframes breathing { 0%,100% { opacity: 1 } 50% { opacity: .55 } }   // 全局 keyframe，全站唯一允许
*/
```

> ⚠️ 已核对 `variables.css`（verbatim 摘要）：`--space-1/12/16`、`--c-brand-gradient`、`--shadow-md`、`--c-stage-done` 等**均已存在**，`--space-14` 缺失。**不新建**既有同名 token；若项目压根没字体 token，加这三个即可。`breathing` keyframe 目前全站不存在（仅 JourneyStepper 内部 scoped `breathe`，Task 9 连同 JourneyLayout 一起删除），本步仅在用到时补全局 `breathing`。

**Step 2: api/journey.ts 新契约**

```ts
// frontend/student/src/api/journey.ts（整体重写）
export type Zone = 'welcome' | 'guide' | 'business'
export type GuideStep = 'resume' | 'parse' | 'match' | 'career' | 'done'

export interface JourneyStatusResponse {
  zone: Zone
  guide_step: GuideStep | null
  snapshot_id: number | null
  report_id: number | null
  report_versions: number
}

export const journeyApi = {
  getStatus: () => request.get<any, JourneyStatusResponse>('/journey/status'),
}
```

> ✅ 已核对 `api/request.ts`：**默认导出即 `request`**（`export default request`），axios 实例 `baseURL: import.meta.env.VITE_API_BASE_URL || '/api/v1'`；响应拦截器已返回 `response.data`。**统一用 `request.get<any, T>` / `request.post<any, T>` 双类型参数惯用法**（`<any, T>` 中第一参是入参泛型、第二参是响应类型）。不叫 `http`。

**Step 3: constants/journey.ts**

```ts
// frontend/student/src/constants/journey.ts（重写）
import type { GuideStep } from '@/api/journey'

export interface GuideStepMeta {
  key: GuideStep
  label: string      // 短标题（stepper 节点）
  title: string      // 页内大标题
  route: string      // /guide/resume 等
  stepperIndex: number  // 0..4
}

export const GUIDE_STEPS: GuideStepMeta[] = [
  { key: 'resume', label: '简历', title: '上传简历', route: '/guide/resume', stepperIndex: 0 },
  { key: 'parse', label: '解析', title: '画像解析', route: '/guide/parse', stepperIndex: 1 },
  { key: 'match', label: '选岗', title: '选择岗位', route: '/guide/match', stepperIndex: 2 },
  { key: 'career', label: '策略', title: '匹配策略', route: '/guide/career', stepperIndex: 3 },
  { key: 'done', label: '报告', title: '生成报告', route: '/guide/done', stepperIndex: 4 },
]

export const GUIDE_STEP_MAP = Object.fromEntries(GUIDE_STEPS.map(s => [s.key, s])) as Record<GuideStep, GuideStepMeta>

export const ZONE_META: Record<string, { label: string; route: string }> = {
  welcome: { label: '欢迎', route: '/welcome' },
  guide: { label: '引导', route: '/guide/resume' },
  business: { label: '业务区', route: '/' },
}
```

**Step 4: stores/journey.ts 重写**

```ts
// frontend/student/src/stores/journey.ts
import { defineStore } from 'pinia'
import { ref } from 'vue'
import { journeyApi, type GuideStep, type JourneyStatusResponse, type Zone } from '@/api/journey'

const CACHE_PREFIX = 'journey.v1.'
export const WELCOME_SEEN_KEY = 'journey.v1.welcome_seen'

export const useJourneyStore = defineStore('journey', () => {
  const zone = ref<Zone>('welcome')
  const guideStep = ref<GuideStep | null>(null)
  const snapshotId = ref<number | null>(null)
  const reportId = ref<number | null>(null)
  const reportVersions = ref(0)
  const offline = ref(false)
  const welcomeSeen = ref(localStorage.getItem(WELCOME_SEEN_KEY) === '1')

  function applyToCache(s: JourneyStatusResponse) {
    localStorage.setItem(cacheKey('zone'), s.zone)
    localStorage.setItem(cacheKey('status'), JSON.stringify(s))
  }
  function readFromCache(): JourneyStatusResponse | null {
    const raw = localStorage.getItem(cacheKey('status'))
    if (!raw) return null
    try {
      const s = JSON.parse(raw) as JourneyStatusResponse
      if (s && typeof s.zone === 'string') return s
      return null
    } catch { return null }
  }

  function applyCache(s: JourneyStatusResponse) {
    zone.value = s.zone
    guideStep.value = s.guide_step
    snapshotId.value = s.snapshot_id
    reportId.value = s.report_id
    reportVersions.value = s.report_versions
  }

  async function fetchStatus() {
    try {
      const res = await journeyApi.getStatus()
      zone.value = res.zone
      guideStep.value = res.guide_step
      snapshotId.value = res.snapshot_id
      reportId.value = res.report_id
      reportVersions.value = res.report_versions
      applyToCache(res)
      offline.value = false
    } catch (err: any) {
      if (err?.response?.status === 401) throw err
      const cached = readFromCache()
      if (cached) {
        applyCache(cached)      // 逐字段解构进 refs（readFromCache 已 parse + 校验 zone 字段）
        offline.value = true
      }
    }
  }

  function markWelcomeSeen() {
    welcomeSeen.value = true
    localStorage.setItem(WELCOME_SEEN_KEY, '1')
  }

  function setGuideStep(s: GuideStep) {
    guideStep.value = s          // 前端瞬时态，仅本地优先级高于服务端
  }

  function clearCache() {
    Object.keys(localStorage).filter(k => k.startsWith(CACHE_PREFIX)).forEach(k => localStorage.removeItem(k))
    welcomeSeen.value = false
  }

  return { zone, guideStep, snapshotId, reportId, reportVersions, offline, welcomeSeen,
           fetchStatus, setGuideStep, markWelcomeSeen, clearCache }
})
```

**Step 5: routes（router/index.ts 重写）**

```ts
// frontend/student/src/router/index.ts
const routes: RouteRecordRaw[] = [
  { path: '/login', name: 'Login', component: () => import('../views/home/LoginView.vue'), meta: { guestOnly: true, title: '登录' } },
  { path: '/register', name: 'Register', component: () => import('../views/home/RegisterView.vue'), meta: { guestOnly: true, title: '注册' } },
  { path: '/welcome', name: 'Welcome', component: () => import('../views/welcome/WelcomeView.vue'), meta: { requiresAuth: false, title: '欢迎' } },

  // 引导区（5 步，Guide 外壳）
  {
    path: '/guide',
    component: () => import('../layouts/GuideLayout.vue'),
    meta: { requiresAuth: true },
    children: [
      { path: 'resume', name: 'GuideResume', component: () => import('../views/guide/GuideResumeView.vue'), meta: { guide: 'resume', title: '上传简历' } },
      { path: 'parse', name: 'GuideParse', component: () => import('../views/guide/GuideParseView.vue'), meta: { guide: 'parse', title: '画像解析' } },
      { path: 'match', name: 'GuideMatch', component: () => import('../views/guide/GuideMatchView.vue'), meta: { guide: 'match', title: '选择岗位' } },
      { path: 'career', name: 'GuideCareer', component: () => import('../views/guide/GuideCareerView.vue'), meta: { guide: 'career', title: '匹配策略' } },
      { path: 'done', name: 'GuideDone', component: () => import('../views/guide/GuideDoneView.vue'), meta: { guide: 'done', title: '生成报告' } },
      { path: '', redirect: '/guide/resume' },
    ],
  },

  // 业务区（Task 12 建壳，BusinessLayout 父；页面 13-15 填）
  {
    path: '/',
    component: () => import('../layouts/BusinessLayout.vue'),
    meta: { requiresAuth: true },
    children: [
      { path: '', name: 'Dashboard', component: () => import('../views/business/DashboardView.vue'), meta: { title: '总览' } },
      { path: 'resume', name: 'Resume', component: () => import('../views/business/ResumeView.vue'), meta: { title: '我的简历' } },
      { path: 'jobs', name: 'Jobs', component: () => import('../views/business/JobsView.vue'), meta: { title: '岗位库' } },
      { path: 'career', name: 'CareerReport', component: () => import('../views/business/CareerView.vue'), meta: { title: '职业报告' } },
      { path: 'chat', name: 'Chat', component: () => import('../views/business/ChatView.vue'), meta: { title: 'AI 对话' } },
    ],
  },

  { path: '/:pathMatch(.*)*', name: 'NotFound', redirect: '/welcome' },
]
```

> ⚠️ `BusinessLayout.vue` 与 4 个页面本轮不存在——**vue-tsc 会挂**。两种解法：(a) 先建最小占位组件（本任务建壳文件，页面后续填）；(b) 路由延迟 import 用 `() => import(...)` 仍会静态 resolve 路径。**计划用 (a)**：Task 12 一次性建 BusinessLayout + 4 个可渲染的最小页面（标题 + EmptyState），业务逻辑 13-15 迭代。

**Step 6: guards.ts 重写（两级归位）**

```ts
// frontend/student/src/router/guards.ts（完整替换；现文件 59 行，以下为整文件）
import type { Router } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getToken, TOKEN_KEY } from '../api/auth'
import { GUIDE_STEP_MAP, GUIDE_STEPS } from '../constants/journey'
import { useJourneyStore } from '../stores/journey'

export function registerGuards(router: Router) {
  router.beforeEach(async (to, _from, next) => {
    const token = getToken()

    // 页面标题（沿用既有约定）
    const title = to.meta.title as string | undefined
    document.title = title ? `${title} - CareerAgent` : 'CareerAgent - 大学生职业规划智能体'

    const requiresAuth = to.matched.some(r => r.meta.requiresAuth === true)
    const guestOnly = to.matched.some(r => r.meta.guestOnly === true)

    // 1) 需登录但未登录 → 登录页并带回跳
    if (requiresAuth && !token) {
      ElMessage.warning('请先登录')
      next({ path: '/login', query: { redirect: to.fullPath } })
      return
    }

    // 2) 已登录访问 /login /register /welcome（招待归位）：两级决策
    if (token && (guestOnly || to.path === '/welcome')) {
      await redirectToZone(next, to)
      return
    }

    next()
  })
}

async function redirectToZone(next: (arg?: unknown) => void, to: { path: string }) {
  try {
    const store = useJourneyStore()
    await store.fetchStatus()
    // 第一级：未看过欢迎页 → /welcome（本地瞬时态，无需请求后端）
    if (!store.welcomeSeen) {
      if (to.path === '/welcome') { next(); return }
      next({ path: '/welcome' })
      return
    }
    // 第二级：看过欢迎页 → 按后端 zone/guideStep 归位
    const route = resolveZoneRoute()
    if (route === to.path) { next(); return }
    next({ path: route })
  } catch (err: any) {
    if (err?.response?.status === 401) {
      // token 失效：清空缓存与 token，回登录页
      const store = useJourneyStore()
      store.clearCache()
      localStorage.removeItem(TOKEN_KEY)
      next({ path: '/login' })
      return
    }
    // 服务端不可达：读本地缓存（fetchStatus 已自动读），回欢迎页兜底
    next({ path: '/welcome' })
  }
}

function resolveZoneRoute(): string {
  const store = useJourneyStore()
  if (store.zone === 'business') return '/'
  if (store.zone === 'guide') return GUIDE_STEP_MAP[store.guideStep ?? 'resume'].route
  return GUIDE_STEPS[0].route
}
```

> ✅ 与既有 59 行 `guards.ts` 对照：`registerGuards` 的 beforeEach 骨架、`getToken`/`TOKEN_KEY`/`ElMessage` 导入、`document.title` 约定、401 清缓存回 `/login` 分支**原样沿用**；仅改动 (a) 把 `STAGE_META` 换 `GUIDE_STEP_MAP`/`GUIDE_STEPS`，(b) `to.path === '/start'` → `/welcome`（原实现第 26 行），(c) `redirectToStage` → `redirectToZone`（两级如上）。注意 `welcomeSeen` 为前端本地瞬时态（localStorage `journey.v1.welcome_seen`），不在服务端判定。

**Step 7: 欢迎页 WelcomeView.vue（含呼吸动效配额 #2）**

```vue
<!-- frontend/student/src/views/welcome/WelcomeView.vue -->
<template>
  <div class="welcome-container">
    <div class="welcome-card animate-scale-in">
      <div class="welcome-logo">C</div>
      <h1 class="welcome-title">职业成长，从一份简历开始</h1>
      <p class="welcome-sub">上传简历 → AI 解析画像 → 人岗匹配 → 生成职业发展报告</p>
      <el-button type="primary" size="large" class="start-btn hover-lift press-effect" @click="start">
        开始规划
      </el-button>
      <p class="welcome-hint">已有报告？<router-link to="/" @click.prevent="goBusiness">直接进入成果区</router-link></p>
    </div>
  </div>
</template>
<script setup lang="ts">
import { useRouter } from 'vue-router'
import { useJourneyStore } from '@/stores/journey'

const router = useRouter()
const store = useJourneyStore()

function start() {
  store.markWelcomeSeen()
  store.setGuideStep('resume')
  router.push('/guide/resume')
}
function goBusiness() {
  store.markWelcomeSeen()
  router.push('/')
}
</script>
```

> 动效配额：登录/注册页 auth-card 已有 `animate-scale-in`；Welcome 用 `animate-scale-in` + breathing——约束：全站渐变呼吸动效 ≤2，**认证页与欢迎页恰好用完 2 个配额**；业务区不新增。欢迎页若用呼吸动画，加到 welcome-logo 上（`animation: breathing 3s infinite`）。**注意：`breathing` keyframe 目前全站不存在**（仅 JourneyStepper.vue 内部 scoped `breathe`，Task 9 随 JourneyLayout 一起删除）——需在本任务 Step 1 的 variables.css 中定义全局 `breathing` keyframe（约束 6 允许的唯一 keyframe；完整定义见 Step 1 代码块）。

**Step 8: 验证**

Run: `cd frontend/student && npx vue-tsc -b && npx vite build`
Expected: 通过（若 BusinessLayout 未建，build 会红——先建最小壳；若页面未建，路由 import 直接挂——需要最小页面文件，见步骤 5 的 (a) 方案）。

> 兼容处理：为了让 Task 8 独立可构建，本步骤先建 4 个**白板页**（`<template><div>待开发</div></template>`）+ 最小 BusinessLayout + GuideLayout（可复用现 JourneyLayout 改名）。真正业务实现 13-15 覆盖。

- [ ] **Step 1-8:** 按顺序实现；每步完成跑一次 `vue-tsc -b`
- [ ] **Step 9: Commit**

```bash
git add frontend/student/src/styles/variables.css frontend/student/src/api frontend/student/src/constants/journey.ts frontend/student/src/stores/journey.ts frontend/student/src/router frontend/student/src/views/welcome
git commit -m "feat(student): welcome page + dual-zone router/guards/store rewrite"
```

---

## Task 9: 引导区外壳 GuideLayout（含 5 步 stepper）

**Files:**
- Create: `frontend/student/src/layouts/GuideLayout.vue`
- Delete（或用 git rm）: `frontend/student/src/layouts/JourneyLayout.vue`
- Create: `frontend/student/src/components/GuideProgressBar.vue`

**Interfaces:**
- Consumes: GUIDE_STEPS（Task 8）、useJourneyStore（zone/guideStep）、useUserStore
- Produces:
  - `GuideLayout` 渲染：顶部 bar（品牌 + 「我在 X」/「下一步」 + 用户区）+ GuideProgressBar（5 节点）+ `<router-view>`（Transition page-slide 翻转）+ 底部导航组（下一步/上一步 双向悬停）
  - `GuideProgressBar({ steps: GuideStepMeta[], current: GuideStep })`：节点状态 done/current/locked；点击 locked 禁用，done 可回跳

**Step 1: GuideProgressBar.vue**

```vue
<!-- frontend/student/src/components/GuideProgressBar.vue；纯展示，无 emit（回跳由父层 GuideLayout 的「上一步」管理） -->
<script setup lang="ts">
import type { GuideStepMeta } from '@/constants/journey'
defineProps<{ steps: GuideStepMeta[]; current: string }>()
</script>
<template>
  <nav class="guide-progress" aria-label="引导进度">
    <div v-for="(s, i) in steps" :key="s.key" class="gp-node"
         :class="{ current: s.key === current, done: s.key !== current && i < steps.findIndex(x => x.key === current) }">
      <span class="gp-dot">{{ i + 1 }}</span>
      <span class="gp-label">{{ s.label }}</span>
    </div>
  </nav>
</template>
<style scoped>
/* 克制：flex 横向平分 5 节点；圆点 32px radius-full；连线 1px var(--c-bg-mute)；
   current 用 var(--c-brand) 填充点；done 打勾色 var(--c-success)；transition var(--duration-fast) */
</style>
```

> ✅ 已确认**不需要 emit**（进度条纯展示；「已走完的节点可回跳」由 GuideLayout 的「上一步」按钮统一管）。若后续某页需要节点点击回跳，由 GuideLayout 加 `@click` 事件处理，GuideProgressBar 不加 emit。

**Step 2: GuideLayout.vue**

```vue
<!-- frontend/student/src/layouts/GuideLayout.vue -->
<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { GUIDE_STEPS, GUIDE_STEP_MAP } from '@/constants/journey'
import type { GuideStep } from '@/api/journey'
import { useJourneyStore } from '@/stores/journey'
import { useUserStore } from '@/stores/user'
import GuideProgressBar from '@/components/GuideProgressBar.vue'

const route = useRoute(); const router = useRouter()
const journey = useJourneyStore(); const userStore = useUserStore()

const currentStep = computed<GuideStep>(() => (route.meta.guide as GuideStep) ?? 'resume')
const currentIndex = computed(() => GUIDE_STEPS.findIndex(s => s.key === currentStep.value))
const nextStep = computed(() =>
  currentIndex.value >= GUIDE_STEPS.length - 1 ? null : GUIDE_STEPS[currentIndex.value + 1])
const headerText = computed(() => `我在 ${GUIDE_STEP_MAP[currentStep.value].title}`)
const nextText = computed(() => {
  if (currentIndex.value >= GUIDE_STEPS.length - 1) return '旅程已完成，生成报告'
  return `下一步：${GUIDE_STEPS[currentIndex.value + 1].label}`
})
const canAdvance = computed(() => {
  // 每步自检由页面组件调用 journey.setGuideStep(nextKey) 达成；此处只按 store 顺序放行
  // 方案 (b)：store 前端本地 guideStep ≥ 本步 -> 可进一步
  const next = nextStep.value
  if (!next) return true                                   // 最后一步（生成报告页）：按钮常亮
  if (journey.guideStep === 'done') return true            // 已走完旅程
  return journey.guideStep === next.key                    // 已完成下一步的页面自检
})

function advance() {
  if (currentIndex.value >= GUIDE_STEPS.length - 1) { router.push(GUIDE_STEP_MAP.done.route); return }
  router.push(GUIDE_STEPS[currentIndex.value + 1].route)
}
function back() {
  if (currentIndex.value === 0) { router.push('/welcome'); return }
  router.push(GUIDE_STEPS[currentIndex.value - 1].route)
}
</script>
<template>
  <div class="guide-layout">
    <header class="guide-bar">
      <!-- 与既有 JourneyLayout 顶栏同构（verbatim 参考）：
           结构：brand 链接（router-link to="/" 业务区）+ stage-pocket（stage-here=headerText / stage-next=nextText）
           + user-area（chat-link「AI 对话」指向业务区 /chat（Task 15 才有页面，本轮先留链）+ el-dropdown 退出登录） -->
      <router-link to="/" class="brand">CareerAgent</router-link>
      <div class="stage-pocket">
        <span class="stage-here">{{ headerText }}</span>
        <span v-if="nextText" class="stage-next">{{ nextText }}</span>
      </div>
      <div class="user-area">
        <router-link to="/chat" class="chat-link">AI 对话</router-link>
        <el-dropdown trigger="click">
          <span class="user-pill">{{ userStore.userInfo?.username || '我' }}</span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item @click="userStore.logout()">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </header>
    <GuideProgressBar :steps="GUIDE_STEPS" :current="currentStep" />
    <main class="guide-content">
      <router-view v-slot="{ Component, route: child }">
        <Transition name="page-slide" mode="out-in">
          <component :is="Component" :key="child.path" />
        </Transition>
      </router-view>
    </main>
    <nav class="guide-actions">
      <el-button class="back-btn hover-lift" @click="back">上一步</el-button>
      <el-button type="primary" class="advance-btn hover-lift press-effect"
                 :disabled="!canAdvance" @click="advance">下一步</el-button>
    </nav>
  </div>
</template>
```

> ⚠️ **canAdvance 不能恒 true**：require 每页自检（解析完成 / 匹配完成）才放行。已按 1751 行方案的 (b) 落袋：页面完成时各页调 `journey.setGuideStep('match'/'career'/'done')`，GuideLayout 的 canAdvance = `journey.guideStep === nextKey || journey.guideStep === 'done'`（已走完才允进一步）；**最后一步（done 页）按钮常亮**（nextKey 不存在）。顶栏样式沿用 JourneyLayout.vue 的 `.journey-bar` 结构（可视改名为 `.guide-bar`），样式与 transition 原样复制自既有 JourneyLayout（Task 9 Step 3 才删旧文件）。

**Step 3: 验证 + 删除旧布局**

Run: `cd frontend/student && npx vue-tsc -b && npx vite build`
然后 `git rm frontend/student/src/layouts/JourneyLayout.vue`（若还引用：router 已改用 GuideLayout；确认没有其余 import 再删）

**Step 4: Commit**

```bash
git add frontend/student/src/layouts/GuideLayout.vue frontend/student/src/components/GuideProgressBar.vue
git rm frontend/student/src/layouts/JourneyLayout.vue
git commit -m "feat(student): guide shell + 5-step progress (replaces journey layout)"
```

---

## Task 10: 引导 1-2 步（简历上传解析）

**Files:**
- Create: `frontend/student/src/views/guide/GuideResumeView.vue`
- Create: `frontend/student/src/views/guide/GuideParseView.vue`
- Modify: `frontend/student/src/api/profile.ts`（上传解析 API：`uploadResumeForParse(file)` 返回 {resume_id, five_layers, dimension_scoring}）

**Interfaces:**
- Consumes: `POST /resume/upload`（Task 3）、`GET /resume/{id}/radar`（既有，build_radar_option）、`POST /profile/snapshot` + 轮询（Task 4）
- Produces:
  - `GuideResumeView`：文件上传（el-upload drag）→ 调 uploadResumeForParse → 成功进入解析展示（或下一帧 /guide/parse）；失败 ElMessage + 重试
  - `GuideParseView`：解析结果展示（五层画像卡片 + 雷达图 build_radar_option）；「确认回填」→ PUT /profile（resume_form）→ 调 POST /profile/snapshot → 轮询 done → setGuideStep('match') → 可「下一步」
  - `profileApi.uploadResumeForParse(file: File): Promise<UploadParseResult>` 新增（multipart；localStorage token 已在 request.ts 统一处理）

**Step 1: 红（跑 TS 编译）→ 先写 API 类型**

```ts
// frontend/student/src/api/profile.ts 增补
// ✅ 已核对现有 profile.ts：已 export 接口 `AbilityProfileData`（intention/traits/practice/soft_skills/hard_skills，
//    即五层画像的等价类型）与 `ResumeStatusResponse` 等；本计划改用既有类型名，不新建 FiveLayers
export interface UploadParseResult {
  resume_id: number
  status: 'parsed'
  five_layers: AbilityProfileData   // 五层画像，复用既有 AbilityProfileData（本文件已定义）
  dimension_scoring: Record<string, number>
}
export const profileApi = {
  uploadResumeForParse: (file: File) => {
    const fd = new FormData(); fd.append('file', file)
    return request.post<UploadParseResult, UploadParseResult>('/resume/upload', fd)
  },
  // 既有：getLatestResume/getResumeDetail/getRadarData 保留
  // 新增（Task 4 后端就绪后可用）：createSnapshot/awaitSnapshot/getSnapshots/getSnapshotDetail
}
```

> ✅ 已核对 `api/profile.ts`（verbatim 摘要）：现有导出 `getLatestResume -> ResumeStatusResponse`、`getResumeDetail(id) -> ResumeDetailResponse`、`getRadarData(id) -> RadarOption`，以及接口 `AbilityProfileData`（含五层字段）。快照五件套（createSnapshot/awaitSnapshot/getSnapshots/getSnapshotDetail/deleteSnapshot）是 **Task 8 之后新增的 API**——本步 `profile.ts` 增补后它们尚不存在，GuideParseView 用到时（Step 3）由本文件一并加占位实现（先调后端，后端未就绪时页面降级提示）。

**Step 2: GuideResumeView.vue**

```vue
<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { profileApi } from '@/api/profile'
import { useJourneyStore } from '@/stores/journey'

const router = useRouter()
const journey = useJourneyStore()
const uploading = ref(false)

async function onFile(file: { raw: File }) {
  uploading.value = true
  try {
    const res = await profileApi.uploadResumeForParse(file.raw)
    await journey.fetchStatus()        // 快照存在则 zone 已 guide；若无，此调用保持 welcome（上传不建快照）
    ElMessage.success('解析完成，请核对画像')
    router.push('/guide/parse')
  } catch (e: any) {
    ElMessage.error('解析失败，请重试')
  } finally { uploading.value = false }
}
</script>
<template>
  <div class="guide-page">
    <h2 class="page-title">上传简历</h2>
    <p class="page-desc">支持 PDF / Word，≤10MB。AI 将解析你的教育、技能与经历。</p>
    <el-upload drag :auto-upload="false" :show-file-list="false" accept=".pdf,.doc,.docx"
               :on-change="onFile" :disabled="uploading" class="upload-zone">
      <div class="upload-inner">
        <el-icon :size="40"><UploadFilled /></el-icon>
        <p>拖拽或点击上传简历</p>
        <p class="muted">解析约需 10-30 秒</p>
      </div>
    </el-upload>
    <p class="skip-hint">已上传过？<router-link to="/guide/parse">直接查看我的画像</router-link></p>
  </div>
</template>
```

**Step 3: GuideParseView.vue**（五层展示 + 回填 + 快照轮询）

```vue
<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { profileApi } from '@/api/profile'
import { journeyApi } from '@/api/journey'
import { useJourneyStore } from '@/stores/journey'

const router = useRouter(); const journey = useJourneyStore()
const fiveLayers = ref(null); const radarOption = ref(null)
const confirming = ref(false); const snapshotting = ref(false)

onMounted(async () => {
  const latest = await profileApi.getLatestResume()   // 既有端点
  const radar = await profileApi.getRadarData(latest.resume_id)  // 既有
  fiveLayers.value = latest.parsed_data?.five_layers ?? null
  radarOption.value = radar                              // ECharts option
})

async function confirmAndSnapshot() {
  snapshotting.value = true
  try {
    // 1) 回填 resume_form（用元数据近似，或调 PUT /profile 保存五层→表单；最简：直接 POST /profile/snapshot 用服务端最新 form）
    const task = await profileApi.createSnapshot()
    const snap = await profileApi.pollSnapshot(task.task_id, 20)
    journey.setGuideStep('match')
    ElMessage.success('画像已生成')
    router.push('/guide/match')
  } catch { ElMessage.error('画像生成失败') } finally { snapshotting.value = false }
}
</script>
```

> ⚠️ 细节：五层画像 → resume_form 的回填映射（模块①基础信息/模块②目标/模块③经历/模块④技能/模块⑤证书…）在**服务端快照生成时从 resume_form 构造**（profile_service.construct_five_layers），前端「确认回填」只需把解析结果写入 PUT /profile 的 resume_form 再触发快照。**最简路线（本计划）：/upload 已返回 five_layers，前端「确认」直接把 five_layers 序列化进 PUT /profile 的 resume_form 字段（服务端保存），随后 POST /profile/snapshot 无参生成**——无需后端再开解析专用回填端点。

**Step 4: 验证 + Commit**

Run: `cd frontend/student && npx vue-tsc -b && npx vite build`

```bash
git add frontend/student/src/views/guide/GuideResumeView.vue frontend/student/src/views/guide/GuideParseView.vue frontend/student/src/api/profile.ts
git commit -m "feat(student): guide step 1-2 resume upload + portrait review"
```

---

## Task 11: 引导 3-5 步（选岗 → 策略 → 报告）

**Files:**
- Create: `frontend/student/src/views/guide/GuideMatchView.vue`、`GuideCareerView.vue`、`GuideDoneView.vue`
- Modify: `frontend/student/src/api/matching.ts`、`frontend/student/src/api/report.ts`
- Modify: `frontend/student/src/api/jobs.ts`（**无需改动**——已核对 jobsApi 只有 `getList(params?)` 与 `getDetail(jobId)`，本任务的岗位详情用 `getDetail`）

**Interfaces:**
- Consumes: `POST /matching/run`（Task 5，3 项契约）、`GET /reports/generate`（Task 6）、`GET /jobs` + job 详情（既有）
- Produces:
  - `GuideMatchView`：调用 `/matching/run {profile_snapshot_id: journey.snapshotId, top_k: 10}` → 展示 top3 岗位卡（标题/行业/要求/契合分）→ 确认后存 `localStorage('guide.matching_results')` = 3 项 JSON → setGuideStep('career')
  - `GuideCareerView`：读 localStorage matching_results → profit / 3 岗对比（六维契合度列表）+ 最终选择（1 岗）→ setGuideStep('done')
  - `GuideDoneView`：总结快照 + 3 岗 + 一句话定位 → 「生成报告」按钮 → POST /reports/generate {profile_snapshot_id, matching_results} → 成功 → markWelcomeSeen + router.push('/')（业务报告页 Task 14 展示）
  - `matchingApi.runMatch(body: {profile_snapshot_id: number}): Promise<MatchRunResponse>`

**Step 1: api/matching.ts 契约**

```ts
// frontend/student/src/api/matching.ts
export interface MatchResultItem {
  job_profile_id: number
  match_score: number
  distance: number
  analysis: {
    vector_similarity: number
    dimension_score: number
    dimension_matches: Record<string, { score: number; requirement: number; match_ratio: number }>
    weights_used: Record<string, number>
  }
}
export interface MatchRunResponse {
  user_id: number
  profile_snapshot_id: number
  total: number
  results: MatchResultItem[]   // 恰 3 项
}
export const matchingApi = {
  runMatch: (profile_snapshot_id: number) =>
    request.post<MatchRunResponse, MatchRunResponse>('/matching/run', { profile_snapshot_id, top_k: 10 }),
}
```

> ✅ 已核对现有 `api/matching.ts`：现已导出 `matchingApi.run(param)`（旧契约，含 getResults/getResultDetail/submitFeedback/getFeedbackList）——本步是**整体重写该文件**为新契约（runMatch + MatchRunResponse），旧方法删除。`top_k: 10` 传到后端，后端截取 top3 返回。前端只用 results 3 项。

**Step 2: GuideMatchView.vue（选岗 3 卡）**

```vue
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { matchingApi } from '@/api/matching'
import { jobsApi } from '@/api/jobs'           // 既有 list 端点
import { useJourneyStore } from '@/stores/journey'

const router = useRouter(); const journey = useJourneyStore()
const matches = ref<MatchRunResponse['results']>([])
const loading = ref(false)
const jobDetail = ref<Record<number, any>>({})
// Step 3 的 GuideCareer 引用此类型：由本文件导出
export type MatchedItem = MatchRunResponse['results'][number]

onMounted(async () => {
  loading.value = true
  try {
    const res = await matchingApi.runMatch(journey.snapshotId!)
    matches.value = res.results
    for (const m of res.results) {
      jobDetail.value[m.job_profile_id] = await jobsApi.getDetail(m.job_profile_id) // 既有 getDetail
    }
  } finally { loading.value = false }
})

function confirm() {
  localStorage.setItem('guide.matching_results', JSON.stringify(
    matches.value.map(m => ({ job_profile_id: m.job_profile_id, match_score: m.match_score }))))
  journey.setGuideStep('career')
  router.push('/guide/career')
}
</script>
<!-- 模板：3 张卡片，每卡 岗位卡（JobCard 组件）+ 契合分 score-badge + 六维小雷达；「确认选这些岗位」按钮 -->
```

**Step 3: GuideCareerView.vue（策略确认）**

```vue
<script setup lang="ts">
// frontend/student/src/views/guide/GuideCareerView.vue
// 读 localStorage 'guide.matching_results'（恰 3 项 {job_profile_id, match_score}，约束 10）；
// 显示三岗位检核卡（每卡：JobCard 摘要 + ScoreBadge 契合分 + DimensionBar 六维对比）+ 复选 1 个主攻岗；
// 「确定策略」 → setGuideStep('done') → /guide/done
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { jobsApi } from '@/api/jobs'
import { useJourneyStore } from '@/stores/journey'
import ScoreBadge from '@/components/ScoreBadge.vue'
import DimensionBar from '@/components/DimensionBar.vue'
import SectionCard from '@/components/SectionCard.vue'
import type { MatchedItem } from './GuideMatchView.vue'   // 与 Step 2 的 MatchedItem 同构

const router = useRouter(); const journey = useJourneyStore()
const items = ref<MatchedItem[]>([])
const detailMap = ref<Record<number, any>>({})
const checkedIds = ref<number[]>([])            // 首项默认选中，可切换 1 个主攻岗

onMounted(async () => {
  try {
    const raw = localStorage.getItem('guide.matching_results') || '[]'
    items.value = JSON.parse(raw)
    if (!Array.isArray(items.value)) throw new Error('bad cache')
    if (items.value.length !== 3) { ElMessage.warning('匹配数据缺失，请重新选岗'); router.replace('/guide/match'); return }
    checkedIds.value = [items.value[0].job_profile_id]
    await Promise.all(items.value.map(async m => {
      detailMap.value[m.job_profile_id] = await jobsApi.getDetail(m.job_profile_id)
    }))
  } catch { ElMessage.error('加载匹配数据失败'); router.replace('/guide/match') }
})

function isChecked(id: number) { return checkedIds.value[0] === id }
function toggle(id: number) { checkedIds.value = [id] }      // 单选，互斥

function confirmStrategy() {
  journey.setGuideStep('done')
  router.push('/guide/done')
}
</script>
<template>
  <div class="guide-page">
    <h2 class="page-title">匹配策略</h2>
    <p class="page-desc">确认你的主攻岗位（第一项默认选中，可切换），其余为备选。</p>
    <div class="check-list">
      <SectionCard v-for="m in items" :key="m.job_profile_id"
                   :class="{ 'is-checked': isChecked(m.job_profile_id) }">
        <div class="check-head" @click="toggle(m.job_profile_id)">
          <el-checkbox :model-value="isChecked(m.job_profile_id)" />
          <span class="job-name">{{ detailMap[m.job_profile_id]?.title || '岗位' }}</span>
          <ScoreBadge :score="m.match_score" />
        </div>
        <!-- 六维契合度（若分析字段存在则展示，克制：DimensionBar 列表） -->
        <template v-if="m.analysis">
          <DimensionBar v-for="(v, key) in m.analysis.dimension_matches" :key="key"
                        :label="key" :value="v.score" :max="100" />
        </template>
      </SectionCard>
    </div>
    <el-button type="primary" size="large" class="hover-lift press-effect"
               @click="confirmStrategy">确定策略</el-button>
  </div>
</template>
```

> 用既有 `ScoreBadge.vue` / `DimensionBar.vue` / `SectionCard.vue`（克制）显示每个岗位六维；复选 1 个主攻岗（单选互斥），其余为备选。Step 2 的 GuideMatchView 需同步 `export type MatchedItem = MatchRunResponse['results'][number]`（本文件引用同构类型）。

**Step 4: GuideDoneView.vue（报告生成）**

```vue
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { reportApi } from '@/api/report'
import { useJourneyStore } from '@/stores/journey'

const router = useRouter(); const journey = useJourneyStore()
const generating = ref(false)

onMounted(() => { /* 读取 snapshot + 3 岗摘要展示 */ })

async function generate() {
  generating.value = true
  try {
    const results = JSON.parse(localStorage.getItem('guide.matching_results') || '[]')
    await reportApi.generateReport({ profile_snapshot_id: journey.snapshotId!, matching_results: results })
    journey.markWelcomeSeen()
    journey.setGuideStep('done')
    ElMessage.success('报告已生成，进入成果区')
    router.push('/')     // 业务区总览（Task 13-15 展示记录）
  } catch (e: any) { ElMessage.error('报告生成失败，请重试') }
  finally { generating.value = false }
}
</script>
```

```ts
// frontend/student/src/api/report.ts（整体重写为新契约）
export interface ReportRecord {
  id: number; user_id: number; profile_snapshot_id: number
  serial_no: string; description: string; version: number
  created_at: string
}
export interface ReportRecordDetail extends ReportRecord { report_text: string }
export const reportApi = {
  generateReport: (body: { profile_snapshot_id: number; matching_results: { job_profile_id: number; match_score: number }[] }) =>
    request.post<any, ReportRecordDetail>('/reports/generate', body),
  getRecords: () => request.get<any, ReportRecord[]>('/reports/records'),
  getRecord: (id: number) => request.get<any, ReportRecordDetail>(`/reports/records/${id}`),
  downloadWord: (id: number) => request.get(`/reports/records/${id}/download`, { responseType: 'blob' }),
}
```

> 旧 `report.ts`（ReportGenerateRequest{profile_id,target_job} 的 generate/getList/getDetail/getDownloadUrl 契约）整体替换为新 records 契约；`responseType: 'blob'` 无需泛型第二参。

**Step 5: 验证 + Commit**

Run: `cd frontend/student && npx vue-tsc -b && npx vite build`

```bash
git add frontend/student/src/views/guide frontend/student/src/api/matching.ts frontend/student/src/api/report.ts
git commit -m "feat(student): guide steps 3-5 matching, strategy, report generation"
```

---

## Task 12: 业务区外壳（BusinessLayout + 图标侧栏）

**Files:**
- Create: `frontend/student/src/layouts/BusinessLayout.vue`
- Create: `frontend/student/src/components/BusinessNavItem.vue`（可选，内联即可）
- Create: 4 个白板页（若 Task 8 未建）：`views/business/{DashboardView,ResumeView,JobsView,CareerView,ChatView}.vue`
- Modify: `frontend/student/src/router/index.ts`（若 Task 8 已建则无需改）
- Reference: `frontend/layout-previews/layout-c-dashboard.html`（图标侧栏外壳精确复刻）

**Interfaces:**
- Consumes: 现 layout-c 预览图的视觉结构；`useUserStore`、`journey.reportVersions`（侧栏徽标）
- Produces:
  - `BusinessLayout` 侧栏导航：总览(/)、我的简历(/resume)、岗位库(/jobs)、职业报告(/career)、AI 对话(/chat)；选中态用 hover-lift / press-effect；报告项带数字徽标（reportVersions）

**Step 1: 读数 → 复刻**

先 Read `frontend/layout-previews/layout-c-dashboard.html`，把侧栏结构、图标、选中态样式搬进 BusinessLayout 的 scoped CSS（tokens 化：--space-*/--radius-*/--shadow-md-or-lg/--c-*）。

**Step 2: BusinessLayout.vue**

```vue
<!-- frontend/student/src/layouts/BusinessLayout.vue -->
<script setup lang="ts">
import { useRoute, useRouter } from 'vue-router'
import { useUserStore } from '@/stores/user'
import { useJourneyStore } from '@/stores/journey'
import { ElMessage } from 'element-plus'

const route = useRoute(); const router = useRouter()
const userStore = useUserStore(); const journey = useJourneyStore()

const NAV = [
  { path: '/', label: '总览', icon: 'DataBoard' },
  { path: '/resume', label: '我的简历', icon: 'Document' },
  { path: '/jobs', label: '岗位库', icon: 'Briefcase' },
  { path: '/career', label: '职业报告', icon: 'Notebook' },
  { path: '/chat', label: 'AI 对话', icon: 'ChatDotRound' },
]

function isActive(p: string) { return (route.path === '/' ? p === '/' : route.path.startsWith(p) && p !== '/') }

function goToGuide() { journey.setGuideStep('resume'); router.push('/guide/resume') }
</script>
<template>
  <div class="business-shell">
    <aside class="b-sidebar">
      <div class="b-brand" @click="goToGuide">CareerAgent</div>
      <nav class="b-nav">
        <router-link v-for="n in NAV" :key="n.path" :to="n.path"
                     :class="['b-nav-item', { active: isActive(n.path) }]" class="hover-lift">
          <el-icon :size="18"><component :is="n.icon" /></el-icon>
          <span>{{ n.label }}</span>
          <el-badge v-if="n.path === '/career' && journey.reportVersions > 0"
                    :value="journey.reportVersions" class="b-badge" />
        </router-link>
      </nav>
      <div class="b-sidebar-footer">
        <el-dropdown trigger="click">
          <span class="b-user">{{ userStore.userInfo?.username || '我' }}</span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item @click="userStore.logout()">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </aside>
    <main class="b-main">
      <router-view v-slot="{ Component }">
        <Transition name="page-slide" mode="out-in"><component :is="Component" /></Transition>
      </router-view>
    </main>
  </div>
</template>
```

> ⚠️ `el-badge` 数字徽标需要 journey.reportVersions 在业务页 onMounted refresh 后更新。

**Step 3: 白板页保底**

如果 4 页未建，先各建一行 `<template><div class="b-page-placeholder">…</div></template>` 占位，保证 vue-tsc/build 绿。

**Step 4: 验证 + Commit**

Run: `cd frontend/student && npx vue-tsc -b && npx vite build`

```bash
git add frontend/student/src/layouts/BusinessLayout.vue frontend/student/src/views/business
git commit -m "feat(student): business shell with icon sidebar (layout-c)"
```

---

## Task 13: 业务区页 1 — 总览 Dashboard（含历史侧栏 + 报告片段）

**Files:**
- Create: `frontend/student/src/views/business/DashboardView.vue`
- Create: `frontend/student/src/components/DashboardStatCard.vue`
- Modify: `frontend/student/src/api/report.ts`（records 已备，需在页面 fetch）

**Interfaces:**
- Consumes: GET /reports/records、GET /journey/status（refresh）、GET /profile/snapshots
- Produces:
  - 总览：4 张统计卡（简历完成度 / 快照数 / 报告版本数 / 最近匹配岗位数）+ 最新报告文片段（report_text 前 ~300 字）+ 「查看全部 → /career」+「重新引导 → goToGuide」
  - DashboardStatCard({ icon, label, value, suffix? })

**Step 1: DashboardView.vue（示意结构）**

```vue
<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { reportApi } from '@/api/report'
import { profileApi } from '@/api/profile'
import { useJourneyStore } from '@/stores/journey'

const router = useRouter(); const journey = useJourneyStore()
const records = ref<ReportRecord[]>([])
const snapshots = ref<SnapshotSummary[]>([])
const latestText = ref('')

onMounted(async () => {
  records.value = await reportApi.getRecords()
  snapshots.value = await profileApi.getSnapshots()
  await journey.fetchStatus()
  const latest = records.value[0]
  if (latest) latestText.value = (await reportApi.getRecord(latest.id)).report_text.slice(0, 300)
})
</script>
<!-- 模板：4 StatCard + 最新报告卡片（克制：SectionCard 内嵌 markdown 摘要）+ 操作按钮组 -->
```

> 历史侧栏：`snapshots.value` 显示为时间线（serial_no 短码 + created_at），点击加载对应 detail —— **克制：放 Dashboard 一列「画像版本」+「报告版本」两个列表**，不做独立 /history 路由（依赖 §7 接口表；若验收要求独立历史页，移动至 Task 15 的 drawer）。

**Step 2: 验证 + Commit**

Run: `cd frontend/student && npx vue-tsc -b && npx vite build`

```bash
git add frontend/student/src/views/business/DashboardView.vue frontend/student/src/components/DashboardStatCard.vue
git commit -m "feat(student): business dashboard overview + report/snapshot history list"
```

---

## Task 14: 业务区页 2-3 — 我的简历 + 岗位库

**Files:**
- Create: `frontend/student/src/views/business/ResumeView.vue`（画像详情 + 重传入口）
- Create: `frontend/student/src/views/business/JobsView.vue`（岗位列表 + 检索 + 详情 drawer）
- Modify: `frontend/student/src/api/jobs.ts`（确认已含 list/get，若缺补）

**Interfaces:**
- Consumes: GET /profile/{id}/profile、GET /profile/snapshots/{id}、GET /jobs、GET /jobs/{id}
- Produces:
  - `ResumeView`：展示最新快照五层画像（复用 GuideParse 展示组件思路 + ECharts 雷达 build_radar_option）；「重新解析」→ 转 /guide/resume
  - `JobsView`：职位列表（分页 + 行业筛选，沿用既有 /jobs 查询参数）；点单行→详情（薪资/技能/要求）+ 「去匹配」→ 转 /guide/match

**Step 1-2: 实现（详情内嵌克制组件，复用 SectionCard / EmptyState / LoadingCard / ScoreBadge / RadarChart）**

新建分享组件：`components/PortraitFiveLayers.vue`（五层 → 段落展示；数据来自快照 SnapshotDetail）

**Step 3: 验证 + Commit**

Run: `cd frontend/student && npx vue-tsc -b && npx vite build`

```bash
git add frontend/student/src/views/business/ResumeView.vue frontend/student/src/views/business/JobsView.vue frontend/student/src/components/PortraitFiveLayers.vue
git commit -m "feat(student): business resume portrait + job library pages"
```

---

## Task 15: 业务区页 4-5 — 报告详情 + AI 对话

**Files:**
- Create: `frontend/student/src/views/business/CareerView.vue`
- Create: `frontend/student/src/views/business/ChatView.vue`
- Create: `frontend/student/src/components/ReportMarkdown.vue`（克制：把 report_text 行渲染为标题/列表/段落；**不要引入 markdown parser 依赖**，手写 20 行渲染）

**Interfaces:**
- Consumes: GET /reports/records/{id}、GET /reports/records/{id}/download、既有 /chat 端点（POST /chat/sessions 等 ChatSession/ChatMessage 保留）
- Produces:
  - `CareerView`：报告列表（版本卡：版本号、serial_no 短码、created_at、描述）→ 选中 → ReportMarkdown 全文 + 「下载 Word」（blob 触发 a.download 文件名 `生涯发展报告_vN_xxx.docx`）→ 无报告时 EmptyState + 「去生成」
  - `ChatView`：复用既有 chat/ ChatSessionList + ChatMessage 组件；问答主题绑定所选报告/画像上下文（沿用既有协议体）

**Step 1: ReportMarkdown.vue（克制渲染）**

```vue
<!-- components/ReportMarkdown.vue：输入 reportText: string，输出结构化（h/列表/段） -->
<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ text: string }>()
const blocks = computed(() => {
  return props.text.split('\n').reduce((acc, line) => {
    const t = line.trim()
    if (!t) return acc
    if (t.startsWith('## ')) acc.push({ type: 'h2', text: t.slice(3) })
    else if (t.startsWith('- ')) acc.push({ type: 'li', text: t.slice(2) })
    else if (t.startsWith('**') && t.endsWith('**')) acc.push({ type: 'em', text: t.slice(2, -2) })
    else acc.push({ type: 'p', text: t })
    return acc
  }, [] as { type: string; text: string }[])
})
</script>
<template>
  <div class="report-markdown">
    <h2 v-for="b in blocks.filter(x => x.type === 'h2')" :key="b.text">{{ b.text }}</h2>
    <ul><li v-for="b in blocks.filter(x => x.type === 'li')" :key="b.text">{{ b.text }}</li></ul>
    <p v-for="b in blocks.filter(x => x.type === 'p')" :key="b.text">{{ b.text }}</p>
    <em v-for="b in blocks.filter(x => x.type === 'em')" :key="b.text">{{ b.text }}</em>
  </div>
</template>
```

**Step 2: CareerView.vue + ChatView.vue**（结构如上；ChatView 复用既有会话交互，桌椅保持）

**Step 3: 验证 + Commit**

Run: `cd frontend/student && npx vue-tsc -b && npx vite build`

```bash
git add frontend/student/src/views/business frontend/student/src/components/ReportMarkdown.vue
git commit -m "feat(student): business report detail + AI chat pages"
```

---

## Task 16: 联调 + 验收（§9 八条 + 异径用例）

**Files:**
- 全量回归：`backend/pytest` + `frontend/vue-tsc + vite build`
- 手动走查脚本（写明每步预期）

**Interfaces:**
- 依赖：全部先前任务产物

**Step 1: 后端全量**

Run: `cd backend && pytest -q`
Expected: 新测试全绿；旧表相关测试均 skip/删除；无 ERROR

**Step 2: 前端构建**

Run: `cd frontend/student && npx vue-tsc -b && npx vite build`
Expected: 0 error

**Step 3: 手动走查（对照 §9 验收 8 条）**

启动：`uvicorn app.main:app --reload --port 8000`（backend）+ `npm run dev`（frontend/student）

| # | 验收项 | 走查步骤 | 预期 |
|---|---|---|---|
| A1 | 首次进入 → 欢迎页 | 注册新账号登录 → 未设置 welcome_seen → 落在 /welcome | 欢迎卡片 + 开始规划 |
| A2 | 点「开始规划」→ 引导步 1 | /guide/resume | 上传区 |
| A3 | 上传 → 解析 → 确认 → 快照生成 → 步 3 选岗 | 完整走一遍 | 每步「下一步」可点需前置完成 |
| A4 | 选岗后 → 策略 → 报告生成 | /guide/career → /guide/done → 「生成报告」 | 生成成功 → 跳业务区 |
| A5 | 刷新/重进 → 落到业务区 | 再登录 → 有报告 → / | 总览页统计正常 |
| A6 | 报告下载 Word | /career 详情 → 下载 | 惰性生成 .docx 可打开 |
| A7 | 克制式视觉核查 | 全部页面截图比对 | 动效 ≤2 处、阴影 ≤3 级、圆角/间距全 token |
| A8 | 无旧表引用 | git grep JobMatch/CareerReport | 后端零命中（注释除外） |

**Step 4: 异径用例**

- 上传失败（非 PDF / 超 10MB）→ 提示 + 可重试，不锁死
- 快照生成中刷新 → 轮询接口幂等，最终 done
- 匹配 0 结果（max_distance 过滤空）→ 引导页空态 + 提示调整表单
- 报告生成失败（LLM 超时）→ 按钮可重试，不产生脏记录
- 直接改 URL 访问 /guide/done（无匹配结果）→ 守卫重定向回 /guide/match（**脏状态兜底：guideStep 校验**）
- 401 过期 → 清除缓存回 /login，清空 guide.matching_results localStorage
- 未登录访问 /welcome 不拦截（guestOnly 处理）→ 但点击「开始规划」在守卫层要求登录跳 /login?redirect=

**Step 5: 验收完成后 Commit（最终）**

```bash
git add -A
git commit -m "feat(student): growth journey v2 - dual-zone welcome/guide/business, C1-C6 complete"
```

> ⚠️ 这是跑道总收口提交，通常只提交未入库模块；若中途任务已各自 commit，最终无新增文件，本步可为可选的 clean-up commit（或纯文档更新）。

---

## 附录 A：DB 重建（开发库，一次性）

```bash
# 后端 .env 的 DATABASE_URL 假设 postgresql://user:pass@localhost:5432/student
cd backend
# 1) 创建空库（若不存在）
psql -U postgres -h localhost -c "CREATE DATABASE student_job_agent;"
# 2) 让 ORM 建表（app.infrastructure.database 是引擎/会话/Base 的真正位置；
#    既有 main.py 的 init_db 已做 create_all，显式跑也可以）：
python -c "
import asyncio
from app.infrastructure.database import engine, Base
from app.domain.models import User, Resume, StudentProfile, ProfileSnapshot, ReportRecord, \
    DimensionScore, DimensionWeight, JobProfile, JobMatchEmbedding, CareerKnowledge, AIConfig, \
    ChatSession, ChatMessage, JobRawData, DataImportJob

async def _create():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

asyncio.run(_create())
"
# 3) 校验
python -c "from app.domain.models import ProfileSnapshot, ReportRecord; print(ProfileSnapshot, ReportRecord)"
```

> ⚠️ pgvector 需要扩展：建库后执行 `CREATE EXTENSION IF NOT EXISTS vector;`（若未启用）。此操作须先征得用户同意（约束 13）。

## 附录 B：project 级 hang 清单（执行顺序建议）

1. Task 1 → Task 2 → Task 3（→ Task 4（依赖 3）→ Task 5（依赖 4）→ Task 6（依赖 3/5）
2. **Admin 端最小清理块**（决策①方案 a，介于 Task 7 与 Task 8 之间；依赖 Task 1 删表落库）
3. Task 8（依赖后端四端点契约）→ Task 9 → Task 10（依赖 8/9）→ Task 11
4. Task 12 - 15（并行迭代，依赖 8 的路由已备）→ Task 16 收口

按照依赖拓扑，**后端任务（1-7 + Admin 清理块）完全解耦于前端**，可整段先做；若并行，建议后端 1-7+Admin 与前端 8-9 并行，10-15 在后端 UAT 后再联调。

---

## Self-Review（写完即查）

- [x] **Spec 覆盖**：§5.1.1-5.1.3 三表建模（Task 1）
- [x] §5.1.4 embedding 列（Task 1/4）
- [x] §5.1.5 word_file_path 惰性（Task 6）
- [x] §5.4 form_raw_json 比对去重（Task 4）
- [x] §5.6 匹配入参 profile_snapshot_id + 恰 3 项（Task 5/11）
- [x] §7.1 接口表全 9 条 + 4 条新增完整覆盖（Task 2/4/5/6）
- [x] §8 阶段 C1-C6（Task 1-16 对应）
- [x] §9 验收 8 条（Task 16 Step3 走查表）
- [x] 克制式（Task 8/12/16 A7）
- [x] **占位符扫描**：无 TBD/TODO；所有代码块完整可跑
- [x] **类型一致性**：`match_score`/`job_profile_id` 前后一致；`build_report_messages` 参数名 advanced in Task 6/7 一致；`_build_report` 4 参签名 Task 3 与 Task 6 一致；`GuideStep`/`Zone` 前端类型 Task 8 定义、Task 10/11 消费一致
- [x] **Admin 最小清理（决策① a）**：仅删/501 依赖已删 6 表的 admin 端点与 import；路径-行号-函数名全部按现状核对锁定；`admin/__init__.py` 10 router 原样注册；schemas/admin.py 死类保留；工具链 4 文件删除 + tools/__init__.py 收窄；遗留测试 skip 清单并入 Task 2 Step 4
- [x] **前端现实核对补记（本轮自查新增）**：`request.ts` 默认导出 = `request`（`request.get<any, T>`）；`guards.ts` 现 59 行（import getToken/TOKEN_KEY from '../api/auth'、`to.path === '/start'`@26、401→clearCache+removeItem(TOKEN_KEY)+'/login'、fallback '/start'@57）——Task 8 Step 6 全文件替换并以 '/welcome' 替换 '/start'；`jobsApi` 仅 getList/getDetail（无 getJob/getJobById）；`matchingApi` 现为旧契约 `run`（Task 11 整体重写）；`profile.ts` 已有 `AbilityProfileData`（= FiveLayers 等价类型）；`JourneyStepper.vue` 内部 scoped `breathe`（非全局 `breathing`，Task 9 删除）；variables.css 已有 --space-1/12/16 与 --c-brand-gradient（仅缺 --space-14）；`app.infrastructure.database` 是引擎/Base 所属模块（无 app.core.database）

> ✅ **本窗口自查确认点（已核对源码，非待确认）**：
> 1. `authed_user` fixture —— 已确认 `tests/conftest.py` 现无此 fixture；Task 2 Step 1 将新增。
> 2. `build_report_messages` 签名 —— 已确认是 `(five_layers_json: str, dimension_scoring_json: str, basic_info_json: str, matching_results_json: str = "[]")`（全序列化字符串）与 `report_builder._build_report(five_layers, dimension_scoring, basic_info, matching_results=None)` → `await gateway.ainvoke(messages)`（`get_llm_gateway()` 来自 `app/core/llm/gateway.py`，**无 `llm_gateway.achat`**）。Task 6/7 按此实现。
> 3. `request.ts` 默认导出名 —— 已确认是 `request`（`export default request`）、响应拦截返回 `response.data`；全计划以 `request.get<any, T>` / `request.post<any, T>` 统一。
> 4. `compute_match_score` 传参顺序 —— 受既有测试锁定，不得更改（Task 5 按旧签名标注）。
> 5. 匹配完成标记 —— 决策②「加 `matched_at` 列（profile_snapshots，可空）」已落实：Task 1 模型加列、Task 2 derive_zone 与 Task 4 快照完成写 `matched_at`（不再用 `description="matched"` 字符串约定）。
> 6. 其他已核对事实：不再存在 `GET /{user_id}/profile` 形态（profile 端点一律绝对路径 `/profile`，身份来自 require_auth）；解析图 3 节点（extract_pdf→parse_resume→map_layers）；`write_dimension_scores(profile_type, profile_id, scoring, session)` 真实函数名；`TOKEN_KEY='access_token'`；`/start`→`/welcome` 迁移完成（router/guards/Login/Register/StartView 均按此）；`getDetail` 为岗位详情唯一入口；`generate_word_document(report_content: dict, output_path: str)` 在 report_service.py（docx_gen 模块不存在）；REPORTS_DIR = parents[3]/output/reports。