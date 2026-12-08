# 项目交接总结（换平台续开发用）

> 生成时间：2026-09-18 · 交接时 HEAD：`322b833`（master）
> 用途：把「项目概要 + 全局约束 + 当前进度」一次性交给新开发平台，让它可以不用重新考古直接从下一个任务继续。

---

## 一、这是什么项目（一句话 + 技术栈）

**项目**：大学生职业规划智能体（前端学生端重构为「成长旅程」双区架构）。
**当前在做的计划**：`docs/superpowers/plans/2026-09-14-student-frontend-growth-journey.md` —— 把学生端从「7 阶段引导式旅程」改造成「欢迎页 + 5 步引导 + 业务区」新架构，后端建新表 `profile_snapshots` / `report_records`，旧表直接删除不做兼容。

| 层 | 技术 |
|---|---|
| 后端 | FastAPI + SQLAlchemy async + PostgreSQL(pgvector) + Redis + Alembic（仅历史，无新迁移）+ langgraph + SilkRoad/DeepSeek 多模型网关 + python-docx |
| 前端学生端 | Vue 3.5 + TS + Vite + Element Plus + Pinia + vue-router + ECharts |
| 前端管理端 | Vue 3（本轮明确不动，约束 8）|
| 测试 | 后端 pytest（容器内跑）；前端 `vue-tsc -b` + `vite build` |
| 部署 | Docker Compose：nginx(:80) + backend(容器内8001→宿主机8002) + postgres + redis(6380) + 学生/管理前端静态站 |

## 二、必读文件清单（按优先级）

| 优先级 | 文件 | 内容 | 何时读 |
|---|---|---|---|
| ★★★ | `docs/superpowers/plans/2026-09-14-student-frontend-growth-journey.md` | **执行计划（2609 行）**：16 个任务的权威 spec、Global Constraints 13 条、每个任务的逐字代码块 | 做主任务前必读对应 Task 段 |
| ★★★ | `.superpowers/sdd/2026-09-14-student-frontend-growth-journey/progress.md` | **进度台账（ledger，gitignored）**：每任务 complete/裁决/BASE commit/遗留事项 | 开工第一件事：看这个确定从哪个任务继续 |
| ★★★ | `docs/superpowers/specs/2026-09-14-student-frontend-growth-journey-design.md` | 设计文档 v1.0.2（§5 数据建模、§7 接口表、§9 八条验收）——计划的最终依据 | 计划里冲突时以此裁决 |
| ★★ | `README.md` | 项目全貌、技术栈、目录结构、启动方式 | 首次接触项目 |
| ★★ | `docs/本地运行启动说明.md` | **端口约定（关键）**：Docker 后端宿主 8002、本地 uvicorn 8001、vite 代理 8002、前端 5173 | 起服务前必读 |
| ★★ | `docs/API.md` | 后端 API 总览 | 写接口时 |
| ★★ | `docs/superpowers/plans/2026-09-12-student-frontend-phase-b.md` | 上一轮前端计划（已完成的阶段 B） | 了解历史决策 |
| ★ | `docs/简历解析模块设计文档.md` `docs/人岗匹配统一评分标准V1.0.md` `docs/岗位数据设计文档.md` `项目开发文档.md` `开发实施文档.md` `前端开发规划报告.md` | 各模块细节 | 深度开发特定模块时 |

## 三、当前进度（截至交接时刻）

### 已完成并提交（master）：

| 任务 | 内容 | 关键 commit |
|---|---|---|
| Task 1 | 数据层：建 profile_snapshots/report_records，删 6 旧表 + 8 画像字段 + AbilityProfile 等 | 463c9f0 |
| Task 2 | journey/status 两级判定（零快照→welcome / 有快照无报告→guide / 有报告→business） | 42562e0 + 5e73eae + ade17f3 |
| Task 3 | 简历解析改 3 节点 parse_graph（解析-only，不再落旧表） | cc4bca6 |
| Task 4 | 异步快照生成 + 轮询端点 + resume_form API | 6871d4d |
| Task 5 | 匹配读快照 embedding + 冻结六维分数 | 0ebc645 |
| Task 6 | 报告 records CRUD + 惰性 Word + 6 模块提示词 | 72254ce + 4c8bf7b |
| Task 7 | 6 模块提示词契约测试 | 19be39b |
| — | Admin 最小清理块（501 端点化 + 工具链裁剪） | f82ef39 |
| Task 8 | 前端基础改造：tokens、双区路由、store、守卫两级归位、欢迎页 | 322b833（HEAD） |

→ **上次验收结论**：Task 8 已通过验收（用户确认），commit 322b833 为干净主干。

### 下一步（排队中）：

- **Task 9**：引导区外壳 GuideLayout（含 5 步 stepper）—— 注意：Task 8 已把 `JourneyLayout.vue` 改名迁移为 `GuideLayout.vue`（commit 322b833），Task 9 只需删除旧的 `views/journey/*` 8 个页面 + `JourneyStepper.vue`。**Task 9 的 BASE = 322b833。**
- Task 10-11：引导 1-2 步、3-5 步（上传解析 → 选岗 → 策略 → 报告）
- Task 12：业务区外壳 BusinessLayout（已有最小壳，需补图标侧栏）
- Task 13-15：业务区 4 页（总览/我的简历/岗位库/报告详情+AI 对话）+ 历史侧栏 + ECharts 字号
- Task 16：联调 + 验收（§9 八条 + 异径用例）

### 未提交的正在进行项（重要）：

1. **登录 502 修复（已修复、未 commit）**：`frontend/student/vite.config.ts` proxy target `http://localhost:8001` → `http://localhost:8002`（Docker 模式后端对宿主暴露 8002；文档「本地运行启动说明.md」明确两模式端口）。**建议立即 commit 或随 Task 9 一并提交。**
2. **学生前端静态站点（独立问题，未修）**：`career_student_frontend` 容器实测 volume 为空 → nginx `http://localhost:80/` 403。根因：学生 Dockerfile `npm run build` 在 builder 阶段被 10 个既有 TS 错误阻断（见下）。全 Docker 部署路线一直未跑通，当前实际开发入口是 **本地 vite（5173）**。

## 四、接手人必须先知道的铁律

1. **严禁 `git add -A` / 全量 stage**。工作区有大量与本计划无关的 dirty/untracked 文件（`-A1`、`2`、`backend/app/api/v1/{auth,users,chat}.py`、`core/agent/nodes.py`、`admin/import_module.py`、dirty 的 career/jobs/profile/matching/report/chat 五个 views、`frontend/student/src/api/{career,chat,jobs,matching,profile,report}.ts`、components 系列、`stores/app.ts`、`vite.config.ts`、`docs/*`、`docker-compose.yml` 等）。**只精确 stage 当前任务的路径**，git status 核对后再 commit。
2. **每个任务完成后 git commit 一次**，commit message 与计划一致（约束 11）。
3. **约束 13：任何新的数据库设计决策必须先向用户中文提问确认**再实现。
4. **不可动**：admin 端（约束 8）、jobs 模块、dirty 的文件（是其他任务的 in-progress，别修）。
5. **验证命令**：
   - 前端（`frontend/student` 本地 npm，node_modules 已装）：`npx vue-tsc -b` + `npx vite build`
   - 后端（Docker 容器）：`docker exec career_backend bash -c "cd /app/backend && python -m pytest ..."`
   - ⚠️ **基线 10 个 TS 错误**存在于 dirty 的 `career/CareerView.vue`(TS2304×1)、`jobs/JobsView.vue`(TS6133×4)、`profile/ProfileView.vue`(TS6133×2+TS7053×2) —— 它们会让 `vue-tsc -b` 永远过不了全局检查（这是 Docker 构建失败的原因）；任务门禁是「本任务文件 0 新增错误 + 该 10 错误基线不变 + vite build 通过」，**不要顺手修这些脏文件**。
6. **模型分层**：转录/机械实现用便宜档模型，评审/集成用标准档，最终整体评审用最强模型。
7. **测试纪律**：SDD 流程 = implementer → review package → task reviewer → ≤5 轮修复 → complete。台账 `progress.md` 是 gitignored 的恢复地图，compaction 后以它和 `git log` 为准。

## 五、目录速览

```
backend/app/
  api/v1/          # FastAPI 路由（journey/profile/matching/reports/resume/jobs/snapshot_task/admin）
  core/            # agent / matching / resume_agent / llm/prompts / rag
  domain/models/   # profile_snapshot / report_record / student_profile / user / job / report(ChatSession等保留) ...
  domain/services/ # matching_service / report_service / resume_service
  schemas/         # journey / profile / matching / reports / resume
frontend/student/src/
  api/             # journey.ts(新契约) + request.ts(默认导出 request, baseURL /api/v1)
  constants/       # journey.ts（GUIDE_STEPS / GUIDE_STEP_MAP / ZONE_META）
  stores/          # journey.ts（zone/guideStep/snapshotId/reportId/welcomeSeen；键前缀 journey.v1.）
  router/          # index.ts + guards.ts（两级归位：local welcomeSeen → backend zone/guideStep）
  layouts/         # GuideLayout.vue（原 JourneyLayout）/ BusinessLayout.vue（最小壳）
  views/           # welcome / guide(5白板) / business(5白板) / home(login/register) / journey(旧8页待 Task9 删)
docs/superpowers/plans/ + specs/ + .superpowers/sdd/.../progress.md
```