# 大学生职业规划智能体 — 学生端成长旅程设计文档 v1（定稿待评审）

> **生成时间**：2026-09-14
> **版本**：v1.0.2（终审定稿：5 项数据决策 + 4 处笔误修正；v1.0.1 = 评审修正：匹配结果→报告传递契约 + 13 项一致性修正）

> **配套后端**：v1.0.0 · 前端 Vue 3.5 + TypeScript + Vite 8 + Element Plus 2.14 + Pinia + ECharts 6
> **取代**：文档《前端开发规划报告.md》§3-§9（2026-09-10，旧旅程信息架构与接口引用已过时）
> **继任**：本设计文档在 2026-09-11 设计基线（见 §2）基础上，将「成长旅程」重构为「**五步引导 + 业务区大厅**」双区结构。

---

## 1. 设计目标与核心理念

> 让学生"先在被引导中完成一次成长，再到大厅自由办理业务"——引导区与业务区共享同一套 API 与数据，差别仅在**流程**，不在**数据**。

### 1.1 三条必须满足的产品要求（用户原话提炼 · 2026-09-13/14 敲定）

1. **两区同构**：引导页（向导）与总业务页（大厅）调用**完全相同**的后端 API，产物**同构同级**。引导页相当于"销售"，逐步引导用户完成产物；业务区相当于"自由办理业务的大厅"，每部分可独立办理（再生成）。差别仅在流程。
2. **产物缓存**：引导页每步生成的画像 / 匹配 / 报告 **缓存到总业务页的对应模块**；业务页独立生成也缓存，同 key、一次生成两处可见。每份产物带版本，历史可回溯。
3. **克制仪式感 + 引导**：开始页 → 欢迎 → 逐步引导；未完成当前步不得跳过，可回退（回到上一步重新上传/重填，或回看内容）；「跳过」= 整段退出进业务区。

### 1.2 范围

- **学生端 student**：按「欢迎页 + 引导五步 + 业务区大厅」重构全部页面与信息架构（§3、§4）。
- **后端**：以现有 P0/P1 修复为基础，**主数据全部落在两张新表**——`profile_snapshots` + `report_records`（§5 存储建模），承载产物版本与历史回溯；旧产物表（ability_profiles / career_reports / job_matches / user_match_embeddings / growth_paths / growth_plans）**直接删除**，不复用、不兼容（用户决策①）。
- **管理端 admin**：不重构（保持现标准 CRUD）；岗位画像由管理端维护（更新机制），学生端仅取最新行情。
- **首页（/）拆壳不动内容**：本次只换外壳，首页内容本身不动，「内容不变、外壳更换、位置可重排」，业务完成后才改。

---

## 2. 现有基线（2026-09-14 现状 + 目标定稿）

| 项目 | 现状 | 证据 |
|------|------|------|
| 学生端页面 | Home 已实现（仪表盘）；Chat/Profile/Matching/Career/Report/Jobs/Resume 为占位或半成品 | `frontend/student/src/views/` |
| 学生端岗位浏览 | 调用 admin 端点（TODO） | `frontend/student/src/api/jobs.ts:56-64` |
| **props 契约（已冻结）** | 五层画像、六维评分、岗位画像 均有后端实现；报告生成实现待按新契约改造 | §3.4 契约表 |
| 设计 Token | 靛蓝紫 `#6366f1` 体系、1200px 容器、12px 圆角、卡片 hover 微抬升 | `frontend/student/src/styles/variables.css` |
| 布局参考 | 业务区布局**引用** `layout-c-dashboard.html`（图标侧边栏 + 状态栏 + 12 列 widget 网格） | `frontend/layout-previews/layout-c-dashboard.html` |
| **产物存储（目标）** | 主数据全部落在 `profile_snapshots` + `report_records` 两张新表（源不可变、派生不可变）；旧产物表直接删除 | §5 |

> **下列旧产物表删除（决策①），后端不再引用**：`ability_profiles` / `career_reports` / `job_matches` / `user_match_embeddings` / `growth_paths` / `growth_plans`。
> **users 表删除 8 个画像字段（决策②），注册仅创建账号**：`real_name` / `age` / `gender` / `school` / `major` / `degree` / `grade` / `grad_year`。
> 旧数据不迁移、开发库 drop 后重建，无需迁移脚本。

---

## 3. 学生端：双区信息架构

### 3.1 两区结构

```
┌─ 欢迎区（requiresAuth；仅"首次使用判定"成立时归位）
│   /welcome 欢迎页
│       ↓ 开始旅程
├─ 引导区（requiresAuth；向导壳 = 顶栏步骤条 + 上一步/下一步/跳过）
│   /guide/resume    ① 简历：文件上传（拖拽/文件夹）或 表单填写（十模块）
│   /guide/parse     ② 解析：调分析 API → 人物画像（五层 + 六维评分 + 雷达图）
│                         ↓ 点击「下一步」自动快照 profile_snapshots
│   /guide/match     ③ 匹配：调向量匹配 + RAG → 3 最匹配岗位画像
│                         （岗位画像为已有资源；每次匹配取最新行情）
│                         ↓ 匹配结果（3 岗位 + 分）传给下一步报告生成（写死文中，不单独落库）
│   /guide/career    ④ 规划：调规划 API → 职业规划报告（六模块）
│                         ↓ 生成时创建 report_records
│   /guide/done      ⑤ 完成：标志"规划已完成"，落业务区首页
│
└─ 业务区（requiresAuth；图标侧边栏壳，layout-c-dashboard）
    /                首页（内容本次不动）
    /resume          简历构建与解析（双入口 + 人物画像展示）
    /jobs            岗位浏览与匹配（岗位库 + 岗位画像 + 人岗匹配）
    /career          职业规划和建议（报告 + 历史版本回看）
    /chat            AI 解答与分析
```

### 3.2 引导流程规则

- 五步 stepper：**简历 → 解析 → 匹配 → 规划 → 完成**（`/guide/resume`→`/guide/parse`→`/guide/match`→`/guide/career`→`/guide/done`）。
- **下一步门控**：当前步未完成 → 下一步禁用（不能带着未完成状态跳下步）。
- **上一步双用途**：可回退。回退支持 ① 重新上传/重新填写，② 回看之前的产物。
- **跳过**：整段退出引导，直接进业务区（`/`）。
- **欢迎页判定**（§3.3）：登录后落上次位置，仅"首次"才弹欢迎。

### 3.3 欢迎页判定标准（方案 C：前端标记 + 后端阶段双重判定）

- **前端**：`welcome_seen` localStorage 标记。**仅两个动作写标记**：① 点「开始旅程」，② 点「跳过直接进入」。单纯关闭页面/离开**不写**，下次登录判定首见仍弹。
- **后端**：`GET /journey/status` 阶段兜底——只查新表，判定两级（决策⑤）：**A. 零画像**（`profile_snapshots` 无记录）→ 欢迎页（`welcome`）；**B. 有画像无报告**（有 `profile_snapshots`、无 `report_records`）→ 引导区「当前步骤」（由前端本地瞬态记忆定位）；**C. 有报告**（有 `report_records`）→ 业务区首页。**无兼容逻辑**（不查旧表、不做旧→新映射）。
- **时机**：登录后**统一落到上次位置**（前端本地记引导步骤；后端 stage 提供两级兜底），只有（无标记 + 零画像）才进欢迎页。

### 3.4 五层画像 + 六维评分契约（已冻结，对齐后端既有工具）

**五层能力画像**（`ParsedResume`，复用后端 `resume_parser` / `five_layer_mapper` / `score_deriver` 工具实现；快照时整体序列化冻结）：

| 层 | 关键字段 |
|---|---|
| intention 意向 | target_industry / target_position / target_city / expected_salary / employment_type / job_level |
| traits 特质 | personality_tags / strengths / values / self_evaluation / evidence |
| practice 实践 | campus_experiences（是否领导力）/ work_experiences / projects（是否原创）/ competitions |
| soft_skills 软技能 | tags / scored / evidence |
| hard_skills 硬技能 | tags / scored / education / certificates / languages |

**六维评分**（`DimensionScoring`，1-5 分，雷达图展示六维得分——六维各一轴）：

| 六维 | 子维度 |
|---|---|
| 专业技术能力 | 核心专业技能、工具与技术栈 |
| 实践经验背景 | 相关经历匹配度、实践深度与产出 |
| 通用软素质 | 沟通协作能力、问题解决能力、责任心与执行力 |
| 职业匹配度 | 方向与行业匹配、地域与薪资匹配 |
| 成长潜力 | 学习能力、进取心与可塑性 |
| 基础资质条件 | 学历与专业对口、资质认证 |

**岗位画像**（已有资源，管理端生成；学生端仅读取）：岗位名/行业/城市/薪资区间/要求硬技能/要求软技能/六维评分。

**职业规划报告**（六模块固定模板，复用并改造 `report_builder` 工具 / `profile_analysis.py` 提示词）：

| # | 模块 | 字数 |
|---|---|---|
| 1 | 个人概况 | 100–300 |
| 2 | 能力优势分析（≥3.5 优势 2-3 个 + 佐证） | 100–300 |
| 3 | 待提升领域（<3.5 方向 2-3 个 + 建议） | 100–300 |
| 4 | 岗位匹配对比分析（3 岗位 × 六维对比 → 差距与匹配理由） | 200–400 |
| 5 | 职业匹配建议 | 100–300 |
| 6 | 成长路径建议（短期/中期/长期 + 时间表，现有模板） | 150–350 |

> 总字数 1500–2000，Markdown 输出，专业亲和语气；阈值/模板后期由用户微调提示词（本版本不微调）。

---

## 4. 表单（无简历入录，固定十模块）

固定模块（从上到下），映射五层：

| # | 模块 | 必填 | 映射 |
|---|---|---|---|
| 1 | 个人信息 | **是** | basic_info |
| 2 | 个人优势 | **是** | traits |
| 3 | 期望职位 | — | intention |
| 4 | 工作经历 | — | practice.work_experiences |
| 5 | 项目经历 | — | practice.projects |
| 6 | 教育经历 | **是** | hard_skills.education |
| 7 | 资格证书 | — | hard_skills.certificates |
| 8 | 社团/组织经历 | — | practice.campus_experiences |
| 9 | 专业技能 | — | 硬技能标签 → hard_skills.tags；软技能描述 → soft_skills（标签型归硬技能、叙述型归软技能） |
| 10 | 自定义模块 | — | LLM 决定归属 + 标注 `origin: custom`；判断不了则留 custom 段独立保留 |

**个人信息模块结构**（含模块①下两级子组 + 模块② 与 模块⑥ 的固定项）：
- **基本信息类**（模块① 固定）：姓名（文本）/ 性别（单选 男·女）/ 出生年月（日期，示例 2005-02）/ 当前求职状态（下拉，示例 离校-随时到岗）
- **联系方式类**（模块① 固定）：电话（文本，必填）/ 微信号（选填）/ 邮箱（选填）/ 出生地（文本）
- **教育经历必填（模块⑥ 固定项）**：学校 / 学历 / 专业 / 入学至毕业年份
- **个人优势必填（模块② 固定项）**：优势标签（多选）/ 自我评价（文本）

**注册即账号、画像全部走表单**：注册只建账号（手机/邮箱 + 密码），不采集任何画像字段；users 表 8 个画像字段删除（决策②）。个人信息、教育经历全部经 `resume_form` 模块①⑥维护，双重写用户表不复存在。**单一权威 `resume_form`，无双源。**

**表单草稿（source）**：十模块原文整体存入 `student_profiles.resume_form`（JSONB，完整多段），上传统一走「解析→用户确认→回填」链路（见 §5.1.1）。快照与报告由表单派生（§5），源（可变）与 派生（不可变）分离。

---

## 5. 存储建模（长期跟踪用户，历史可回溯）

- **权威状态 = 后端**：产物全部后端落库（非前端 localStorage 持久），支持登录重登、跨设备、长期追踪。
- 历史记录**不可变**（报告死数据）；回顾时展示当时的版本。
- **核心原则**：**源（草稿，可变）与 派生（快照/报告，不可变）必须分离**。

### 5.1 数据模型（一源两派：1 张源表 + 2 张派生表）

| 表 | 角色 | 形态 | 可变性 |
|---|---|---|---|
| `student_profiles` | **源（草稿）** | `resume_form` JSONB（十模块原文）| 可变（PUT） |
| `profile_snapshots` | 派生（快照） | 五层画像 + 六维评分 + **画像向量（embedding）** | 不可变 |
| `report_records` | 报告死数据 | 六模块报告全文 + 画像引用 + **Word 路径（惰性）** | 不可变 |
| ~~`resume_drafts`~~ | ~~取消~~ | — | — |

> 旧产物表 `ability_profiles` / `career_reports` / `job_matches` / `user_match_embeddings` / `growth_paths` / `growth_plans` **全部删除**（决策①），开发库 drop 后重建；`resumes` 表（上传记录）保留，作为解析-回填流程的行为证据，不再产生画像/报告副作用。

### 5.1.1 `student_profiles`（源表升级）

**结构**：十模块原文整体存 `resume_form` 一个 JSONB 列（完整多段）；**无独立 resume_drafts 表**。
- **快照零拼装**：整体读写、快照直接读 data 生成、加模块不改表。
- 原扁平列（internship/project/other_experience/skills/certificates/self_intro/target_industry/target_position/weekly_hours）**全部废弃**——决策②下整块转换为 `resume_form`，**不迁移、不兼容、DROP 后重建**（不产生回填脚本）。

### 5.1.2 `profile_snapshots`（人物画像版本快照）

| 字段 | 说明 |
|---|---|
| id | PK |
| user_id | FK users（无唯一约束；同用户可多版本） |
| version | 用户维度递增序号 1,2,3… |
| form_raw_json | `resume_form` 原文（快照时一并序列化存入，历史可还原当时的表单原文）|
| five_layers_json | 五层画像 JSON |
| six_dim_scores_json | 六维评分 JSON |
| embedding | 用户画像向量（快照生成时同步算出并**冻结**；决策③）|
| serial_no | 全库唯一 uuid（命名用）|
| description | 说明（可空；业务区保存时用户备注，引导时默认留空）|
| created_at | 创建时间 |

**向量与匹配（决策③）**：快照时算 `embedding` 并随快照冻结论语——匹配不再依赖 `ability_profiles.id`，直接基于快照的 `embedding` 查询；`POST /matching/run` 入参 `profile_id` 改为 `profile_snapshot_id`；旧向量表 `user_match_embeddings` 一并删除。**结论：向量随快照走，匹配只读快照。**

### 5.1.3 `report_records`（职业规划报告版本，死数据）

| 字段 | 说明 |
|---|---|
| id | PK |
| user_id | FK users |
| profile_snapshot_id | FK profile_snapshots.id（生成时的画像版本）|
| version | 用户维度递增序号 1,2,3… |
| report_text | Markdown 报告全文（岗位信息/排名/打分已写死文中）|
| word_file_path | Word 导出文件路径（**惰性生成**：首次下载时生成并缓存路径，决策④）|
| serial_no | 全库唯一 uuid |
| description | 说明（可空）|
| created_at | 创建时间 |

**关联**：报告只关联 `profile_snapshot_id` + `user_id`，无独立岗位关联表。生成时接收 `matching_results`（3 岗位 + 分）作为**输入**，岗位信息/排名/打分在生成时写死进 `report_text`；再次匹配始终取**最新**岗位行情。

**`POST /reports/generate` 入参契约**：

```json
{
  "profile_snapshot_id": "uuid…",       // 本次画像版本（必填）
  "matching_results": [                  // 引导步骤③内存结果按序传入，恰 3 项
    { "job_profile_id": "uuid…", "match_score": 0.86 },
    { "job_profile_id": "uuid…", "match_score": 0.74 },
    { "job_profile_id": "uuid…", "match_score": 0.61 }
  ]
}
```

报告服务按各 `job_profile_id` 取**最新**岗位画像（详情/六维），与快照六维做「3 岗位 × 6 维」对比，写死进 `report_text`；岗位信息不落任何独立关系表。

**报告生成失败重试**：重试时前端重新传入**同一组** `matching_results`（保证一致）——即生成请求幂等可重试、失败不产生半截报告。

### 5.2 字段废弃（旧扁平字段直接删除，不迁移）

决策②：`student_profiles` 旧扁平列与 `users` 8 个画像字段**整体 DROP，不生成回填脚本**；开发库 drop 后重建。历史快照/报告随旧表删除。

| 旧字段 | 状态说明 |
|---|---|
| `student_profiles.internship / project / other_experience / skills / certificates / self_intro / target_industry / target_position / weekly_hours` | 废弃删除；`resume_form` 对应模块：工作经历 / 项目经历 / 工作经历（唯一目标位置）/ 专业技能 / 资格证书 / 个人优势（自我评价）/ 期望职位 / 期望职位 / 自定义模块（每周可投入小时数） |
| `users.real_name / age / gender / school / major / degree / grade / grad_year` | 废弃删除；个人信息 → `resume_form` 模块①、教育经历 → 模块⑥ |
| `ability_profiles / career_reports / job_matches / user_match_embeddings / growth_paths / growth_plans` | 旧产物表整表删除 |

### 5.3 读写路径

| 端点 | 行为 | 说明 |
|---|---|---|
| `PUT /api/v1/profile` | 更新 `student_profiles.resume_form` | 整体读写，仅表单数据源；`users` 表不再写入画像字段（决策②）|
| `GET /api/v1/profile` | 返回**展开结构**（十模块树） | 前端直接渲染 |
| `POST /api/v1/resume/upload` | 解析并返回（**不写源**） | 用户确认后 `PUT /profile` 回填 |
| `POST /api/v1/profile/snapshot` | 从 `resume_form` 生成快照（含五层/六维/**embedding**）| **异步 + 轮询**；成功返回 `task_id` |
| `GET /api/v1/profile/snapshot/{task_id}` | 轮询快照任务状态 | 返回 `status=processing/success/failed` + 成功时 `snapshot_id` |
| `POST /api/v1/matching/run` | 匹配（入参 `profile_snapshot_id`，决策③）| — |
| `POST /api/v1/reports/generate` | 生成报告（入参 `profile_snapshot_id`+`matching_results`，决策①）| — |
| `GET /api/v1/reports/records/{id}` | 惰性生成 Word + 缓存路径 + 返回文件（决策④）| — |

### 5.4 快照触发时机（防重复快照策略）

- **防重复策略**：进入下一步时，若 `resume_form` 表单内容未变 → **不重复生成快照**；仅当 `resume_form` 有变更时才生成新版本。若用户修改后继续，前端明确提示「本次修改将生成新画像版本」，让用户知情。
- **比对基准**：以最近一次**生成过快照的 `resume_form` 原文**为基准（服务端比对 `form_raw_json` 是否变化），而非逐个模块 diff。
- **引导区**：点击「下一步」→ 触发快照（仅当内容变更）；解析步骤生成画像快照；匹配步骤的匹配结果（3 岗位 + 分）传给下一步报告生成（作为入参，写死文中）；回退→修改→再下一步→（内容有变才）再次快照。
- **业务区**：用户手动点击「保存」时生成画像快照（同样按变更判定）。
- **报告生成**：生成时创建 report_records（死数据）。

### 5.5 历史展示

- 画像历史 / 报告历史分别可查；侧边栏选择历史版本（参考 DeepSeek 历史回看机制）。
- 命名 = `画像版本号 + 日期 + 说明`；`user_id` 维度可查全部版本。
- 对比能力**本次不做**：同类型新旧版本对比归入 AI 对话功能，beyond scope（本版本无 report_type/title/summary 类型区分字段）。

---

## 6. 设计系统：克制仪式感 + 业务区布局

### 6.1 布局骨架（两壳）

- **引导壳**：沿用现有 `JourneyLayout`（顶栏 + Stepper + 阶段内容 + 底部推进区，见 Phase B §4.2）。Stepper 5 节点 = 简历→解析→匹配→规划→完成。
- **业务区壳**：**引用 `layout-c-dashboard.html`** —— 64px 图标侧边栏（logo C + nav-icon-items + hover tooltip + active 态）+ 主区域（状态栏：问候 + 快捷操作 + 用户 pill + 12 列 widget 网格）。侧边栏 5 项：首页 / 简历构建与解析 / 岗位浏览与匹配 / 职业规划和建议 / AI 解答与分析。
- **补充**：home 顶部状态栏除外，历史版本回看用侧边栏方式（§5.5）。

### 6.2 设计 Token

- **保留**：品牌色靛蓝紫 `#6366f1` 渐变体系、中性色阶、阴影、1200px 容器、12/16/20px 圆角。
- **新增**：`--font-display`（Noto Serif SC，仅 hero/阶段标题）；间距节奏收窄（`--space-12`/`--space-16`）；阶段低饱和辅助色（仅 stepper 节点与阶段标签）。
- **克制原则**：全站 ≤2 种强调动效、≤3 档阴影、圆角/间距全部 token 表；任何新增视觉元素必须以 token 定义。

### 6.3 微交互

- 画像解析等待：五层能力分层点亮（意向→特质→实践→软技能→硬技能，~600ms）
- 岗位匹配等待：星点聚拢（≤3s）
- 阶段推进反馈：完成节点 ✓ 柔光圈扩散 + 下一步按钮高亮

---

## 7. 接口契约（目标态；后端按此改造）

### 7.1 学生端 ↔ 后端

| 页面 | 端点 | 现状态 |
|---|---|---|
| 欢迎判定 | `GET /journey/status` | 重写（只查新表；两级判定：零画像→`welcome`；有画像无报告→`guide`；有报告→业务区）|
| 简历-上传 | `POST /resume/upload`（解析并返回，**不写源**）*行为已改为不写源* → 用户确认后 `PUT /profile` 回填 | 已有（行为变更）|
| 简历-表单 | `PUT /profile`（更新 `resume_form`）*行为已改为更新 resume_form*；`GET /profile`（返回展开结构）*行为已改为返回展开结构* | 已有（行为变更）|
| 解析-画像 | 快照成功后的 `GET /profile/snapshots/{id}`（完整五层/六维/画像）| 🆕 |
| 画像快照 | `POST /profile/snapshot`（从 `resume_form` 生成快照含 **embedding**，**异步 + 轮询**）| 🆕 |
| 快照轮询 | `GET /profile/snapshot/{task_id}`（`status=processing/success/failed` + `snapshot_id`）| 🆕 |
| 匹配-画像 | `POST /matching/run`（入参 `profile_snapshot_id`）→ `GET /matching/results/{id}` | 已有（行为变更）|
| 岗位浏览 | `GET /jobs`、`GET /jobs/{id}` | 已有 |
| 报告-生成 | `POST /reports/generate`（入参含 `matching_results`，见 §5.1.3）| 已有（行为变更）|
| 报告-查看 | `GET /reports/records/{id}`（完整报告 + 惰性 Word）| 🆕 |
| 历史版本 | **新增** `GET /profile/snapshots`（列表：id/version/serial_no/description/created_at）、`GET /profile/snapshots/{id}`（完整快照）| 🆕 |
| 历史版本 | **新增** `GET /reports/records`（列表：id/version/profile_snapshot_id/serial_no/description/created_at）、`GET /reports/records/{id}`（完整报告）| 🆕 |
| 报告-下载 | `GET /reports/records/{id}/download`→ `GET /reports/{id}/download`（惰性生成 Word 路径，决策④）| 🆕 |

### 7.2 节点错误态与加载态（统一契约）

**错误态**（失败均 `4xx/5xx` + 稳定 error_code，前端统一错误条；可重试类不自动重试，由用户重按）：
- **上传失败**：PDF 非法/空 → `RESUME_PARSE_FAIL` 错误条，可重选文件。
- **解析失败**：解析超时/无有效内容 → 错误条 + 定位到出错步骤，流程不损坏（已在业务区的成果不丢）。
- **快照失败**：任务 `status=failed` → 提示重试快照；不做事务回滚对 `resume_form` 的影响（源不变，可重快照）。
- **匹配超时**：≥120s → 错误条「匹配超时，请重试」，步骤不离开。
- **报告生成失败**：错误条 + 可重试；重试时重新传入同一组 `matching_results`（保证一致）。

**加载态**（均 ≤ 某时限后进错误态）：
- 画像解析等待：五层能力分层点亮（意向→特质→实践→软技能→硬技能，~600ms）。
- 岗位匹配等待：星点聚拢（≤3s）。
- 快照轮询：`processing` 中展示进度。
- 阶段推进反馈：完成节点 ✓ 柔光圈扩散 + 下一步按钮高亮。

### 7.3 管理端

沿用现有 `/api/v1/admin/*`；岗位画像由管理端维护（更新机制，本设计不触碰）。

### 7.4 产物缓存

`localStorage` 仅用于**本地展示加速**（引导步骤间瞬态），权威存储后端两表；登出清理 `welcome_seen` 等本地标记。

---

## 8. 实施顺序（阶段 C 重构，替换 Phase B 的阶段 C 原案）

**阶段 C1 — 数据与路由重构**：后端新表 + 前端新路由（在 Phase B 阶段 C 原案基础上**增量替换**：路由表、guards、欢迎判定；原案其余页面/布局保留）。欢迎页判定（§3.3 修正）：`welcome_seen` 仅「开始旅程/跳过直接进入」两种动作才写入；单纯关闭/离开不写。
**阶段 C2 — 欢迎页**：hero + 单一 CTA + 「跳过直接进入」。
**阶段 C3 — 引导区五页**：resume（上传+表单双入口）→ parse（画像成果）→ match（匹配+岗位画像+对比雷达）→ career（报告）→ done。
**阶段 C4 — 业务区壳**：图标侧边栏壳（layout-c-dashboard）。
**阶段 C5 — 业务区四页**：/ 首页（不动）、/resume、/jobs、/career（+历史版本回看）、/chat。
**阶段 C6 — 联调与验收**：全流程走查、双端构建。

---

## 9. 验收标准

1. 新用户首次登录 → 欢迎页（若判定"首次"）→ 引导五步 → 完成 → 落业务区首页；已有数据用户（有 `profile_snapshots`/`report_records`）落上次位置，不弹欢迎。
2. 引导每一步产物：画像/匹配/报告均基于**新表**（`profile_snapshots`（含 embedding）/ `report_records`）落库与展示；业务区独立再生成亦缓存（同 key）。旧产物表（ability_profiles 等）无残留引用、无查询路径（决策①）。
3. 每步「下一步」门控正确：未完成禁点；上一步可回退重来/回看；「跳过」直达业务区。
4. 历史版本：侧边栏可选任意画像/报告版本，命名含版本号+日期+说明（无对比功能）。
5. 人物画像展示：基础资料卡片 + 雷达图 + 五层能力卡片（数据来自快照）；岗位画像卡片：岗位名/行业/城市/薪资/硬软技能/六维评分。
6. 报告：六模块完整；1500–2000 字；Markdown 渲染；成长路径模块段落结构符合现有模板；Word 惰性下载可用。
7. 首页内容保持不变；双端 `vue-tsc -b && vite build` 通过。
8. 注册仅创建账号（手机/邮箱 + 密码），无画像字段采集；`/profile` 单一读写 `resume_form`（决策②）。