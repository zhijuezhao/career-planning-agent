# C 方案改动清单：证据溯源 + 抽取/打分分离（学生侧简历解析）

> 状态：**改动清单，供落地执行**；本清单只覆盖学生简历解析链路，不改动匹配公式、向量通道与岗位侧画像。
> 口径来源：已逐一核对现有生产代码（文件/行号见文末附录），不凭印象写。
> 执行原则：先在 `ab_test/` 沙箱跑通 A/B/C 三方对照，再按里程碑渐进进生产，旧链路保留可回滚。

## 0. 三个落地目标 → 对应改动

| 目标 | 落地形态 | 主要改动组 |
|---|---|---|
| ① 证据 evidence 可溯源，六维打分可溯源到文本 | 抽取阶段产出带 id 的证据池；六维分数回指证据 id、摘句、打分理由；随快照冻结 | G1 契约、G3 打分、G5 落库、G7 前端 |
| ② 抽取与打分分块；抽取文本供六维打分；五层抽取文本提供证据；抽取只结构化归位、不改语义 | 一次 LLM 只做事实抽取与归位（不出分），产出五层结构 + 证据池；打分阶段只吃证据池；提示词明令禁止评价/新增结论/改写事实 | G2 抽取、G3 打分、G4 编排 |
| ③ 六维在结构化文本基础上打分，有文本支撑更精准 | 逐维打分只看该维预过滤后的结构化证据；本地闸门校验分数-证据-子维一致性 | G3 打分、G8 兜底、G9 测试 |

## 1. 设计红线（写进提示词与校验，不可突破）

1. **抽取层只做事实归位**：从原文摘述事实、归入对应槽位；不做评价、不打分、不写形容词结论、不补简历里没发生的内容；缺失留空（null/[]）。
2. **语义保真**：结构化是"换排列方式"，不是"换内容"；条目文本必须能在原文找到依据，时间/机构/角色/数字不被改写。
3. **证据池是唯一打分依据**：每条六维分数必须引用证据池中的条目 id；有分必有证据，无证据给 null。
4. **缺维隔离**：某一维打分失败/无证据 → 该维 null，其余五维照常产出，不连坐整条。
5. **向后兼容**：旧快照没有证据字段时按空处理，读取侧不得报错；匹配用的扁平 `six_dim_scores` 结构保持不变。

## 2. 现状盘点（已核对）

| 环节 | 现状（文件依据） | 缺口 |
|---|---|---|
| 抽取/打分 | 单次 LLM 同时出五层 + 六维（`prompts/resume_parsing.py` 整份混合 Schema；`tools/resume_parser.py:28-47`） | 抽取与打分耦合；抽取夹带评价；分数无证据链路 |
| 打分契约 | `SubDimensionScores` 只有 `score / sub_dimensions`（`schemas.py:150-201`） | 无 `evidence_refs / snippet / reason` 字段 |
| 证据模型 | 无证据条目结构；快照表无证据列（`profile_snapshot.py:21-27`） | 证据无处存、不可溯源 |
| 编排 | 三节点 `extract_pdf → parse_resume → map_layers`，打分在解析节点（`parse_graph.py:33-40`） | 抽取/打分未拆节点 |
| 匹配缺维 | 已具备"任一侧缺维跳过 + 权重再归一"（`job_matcher.py:377-398`） | 本次保持不动 |
| 类型校验 | 竞赛/经历/项目 `period: str = ""` 不接受 null；教育经历 `period: str | None` 口径不一致（`schemas.py:69/78/87/97/119`） | 模型给 `null` 即整条 ValidationError 降级（本次实测已触发） |
| 前端 | 六维只渲染名字+分数（`GuideParseView.vue:118-125, 421-426`） | 无证据/摘句/理由展示 |
| 快照落库 | `six_dim_scores_json` 存扁平映射（`snapshot_service.py:22-51, 109-110`）；证据无落点 | 需新增证据池存储，扁平映射保持不变 |

## 3. 改动项明细

### G1 数据契约 —— `backend/app/core/resume_agent/schemas.py`

| # | 改动 | 类型 | 说明 / 风险 |
|---|---|---|---|
| 1.1 | 新增 `EvidenceItem` 模型：`id: str`、`type: str`、`title: str`、`text: str`、`skills: list[str]`、`supports_dimensions: list[str]`、可选 `source_layer: str`（标明来自五层哪一块） | 新增 | `supports_dimensions` 用 `DIMENSION_ORDER` 白名单过滤；`id` 池内唯一 |
| 1.2 | `SubDimensionScores` 增可选字段：`evidence_refs: list[str] = []`、`snippet: str \| None = None`、`reason: str \| None = None` | 修改 | 全部带默认值，旧序列化/旧快照兼容；现有量程/步长/子维平均校验不动 |
| 1.3 | **不建平行根模型**：`ParsedResume` 增可选 `evidence_pool: list[EvidenceItem] = []`，仍是全链路唯一统一壳；抽取阶段产物先用内部 `dict` 承载，在服务层做轻校验后挂入该字段 | 修改 | 现有 5+ 处 `map_to_five_layers(ParsedResume.model_validate(...))` 调用点签名不变；`evidence_pool` 缺省空列表，旧数据/旧校验兼容；mapper 不识别该字段即忽略 |
| 1.3a | 服务层轻校验（抽取环节）：证据条目形状、`id` 池内唯一、`supports_dimensions` 落在六维白名单、必填字段非空；不要求此时满足 `ParsedResume` 全套强校验 | 新增 | 与 1.5 的"引用 id 闭合"分工：1.3a 校验池自身合法，1.5 校验打分引用的 id 都能在池中找到 |
| 1.4 | 字符串期段/短文本字段统一接受 `None`：`period` 等在 validator 内归一为 `""`；与教育经历口径对齐 | 修改 | 顺带修本次 `period=null → ValidationError`；注意下游任何按 `str` 拼接处复查 None 兼容 |
| 1.5 | 契约校验：六维 `evidence_refs` 中的 id 必须存在于证据池（模型层或服务层闸门二选一，建议服务层，便于报错带 id） | 新增 | 防打分模型编造引用 |

### G2 抽取服务与提示词 —— 新增 `core/resume_agent/tools/extractor.py`（或同级模块）

| # | 改动 | 类型 | 说明 / 风险 |
|---|---|---|---|
| 2.1 | 新增抽取系统提示词：纯事实抽取；输出 `basic_info + 五层槽位 + evidence_pool`；明确禁止评价/打分/形容词结论 | 新增 | 复用现有 `render_rubric`？**不**——抽取层不挂量表，量表只进打分提示词 |
| 2.2 | 提示词强制覆盖易漏条目类型：`intention`（目标岗位/行业/城市/薪资）、`course`、`cert`、`education`、`work`、`project`、`soft`、`other`；一条证据可多维多标 | 新增 | 修本次实测暴露的"意向漏抽、成长潜力漏挂项目证据" |
| 2.3 | 语义保真条款写入提示词：摘述保留原文事实，时间/机构/角色/数字不改；原文没有的信息留空，不推断、不补全 | 新增 | 对应目标②"重构结构不改语义" |
| 2.4 | 抽取服务：1 次 LLM → 宽松 JSON 解析为内部 dict → 按 1.3a 做服务层轻校验 → 归一 None 字段 → 挂入 `ParsedResume.evidence_pool`；返回五层结构 + 证据池 + 原始输出留痕 | 新增 | 不新建 `ExtractedProfile` 根模型；复用 `_strip_json_fences / parse_json_lenient` 思路；PII 脱敏日志沿用 `log_safe_summary` |
| 2.5 | 抽取失败分类：JSON 非法 / 校验失败 / 模型异常，分别记录错误类型与摘要；**不产出静默空画像入库**（与现状降级行为区分，见 8.2） | 修改 | 现状 `resume_parser.py:37-45` 失败置空 `ParsedResume()`；C 方案改为可区分的错误状态 |

### G3 逐维打分服务 —— 新增 `core/resume_agent/tools/dimension_scorer.py`（同级）

| # | 改动 | 类型 | 说明 / 风险 |
|---|---|---|---|
| 3.1 | 逐维打分提示词：公共锚点量表（`render_rubric("candidate")`）+ 单维焦点；只评指定一维；输出 `score / sub_dimensions / evidence_refs / snippet / reason` | 新增 | 量表来源仍是 `rubrics.py`，不在提示词里写死 |
| 3.2 | 证据预过滤：按 `supports_dimensions` 只取该维相关条目喂给打分模型 | 新增 | 修本次实测 B 输入 token 4.29× 的重复携带问题 |
| 3.3 | 并发执行六维（建议信号量限 3）；单维失败重试 1 次；仍失败该维置 `null`，其余继续 | 新增 | 调用次数/并发/重试为待拍板参数（见 §6） |
| 3.4 | 本地校验闸门：量程 1.0–10.0、步长 0.1、子维等权平均容差 0.15、顶层 null 时子维必须空、有分必须有证据、引用 id 闭合 | 新增 | 复用 `schemas._ensure_tenth` 与现有 validator 口径 |
| 3.5 | 组装 `DimensionScoring`：六键齐全；`total_dim_score` = 非空维等权平均；全空为 null | 修改/新增 | 结构与现有 `DimensionScoring` 对齐，便于匹配与前端复用 |

### G4 编排串联 —— `core/resume_agent/parse_graph.py`、`core/resume_agent/graph.py`

| # | 改动 | 类型 | 说明 / 风险 |
|---|---|---|---|
| 4.1 | 解析链路拆为：`extract_pdf → extract_profile(抽取归位) → score_dimensions(逐维打分) → map_layers` | 修改 | 保留 `map_layers` 产出五层对外结构；不再由解析节点一次性出分 |
| 4.2 | `ParseState` 增 `evidence_pool`；返回结构带证据池与逐维明细 | 修改 | `parse_resume_only` 返回字典同步增加 `evidence_pool` |
| 4.3 | 状态分级：抽取硬失败 → 整体不可用、返回明确错误；打分部分失败 → 带 null 维继续 | 新增 | 对应兜底矩阵；不触发 embedding（向量仍在快照阶段计算） |
| 4.4 | 旧 7 节点 `graph.py` 死代码不迁移；本次只改生产在用的 `parse_graph.py` 链路 | 不动 | 避免改到测试专用死代码（早期检测结论） |

### G5 落库 —— 模型、迁移、快照服务

| # | 改动 | 类型 | 说明 / 风险 |
|---|---|---|---|
| 5.1 | `ProfileSnapshot` 增 `evidence_pool_json: Mapped[dict] \| None`（JSONB，可空） | 修改 | 旧快照该列为 null；独立列 vs 并入五层 JSON 为待拍板（§6） |
| 5.2 | 新增 alembic 迁移：加可空 JSONB 列；不回填旧数据（回填策略另议） | 新增 | 迁移需幂等、可回滚；不触碰 `embedding` 列 |
| 5.3 | `snapshot_service.create_profile_snapshot`：把证据池随快照冻结落库；`six_dim_scores_json` 维持扁平映射不变 | 修改 | 匹配服务读取路径不动；`form_raw_json` 同时保留完整结构便于追溯 |
| 5.4 | `rubric_version` 随本次打分冻结写入；证据结构版本可一并记录，便于后续口径审计 | 修改 | 沿用现有 `rubric_version` 机制 |

### G6 匹配侧 —— 本次基本不动

| # | 改动 | 类型 | 说明 |
|---|---|---|---|
| 6.1 | 缺维跳过 + 权重再归一保持现状（`job_matcher.py:377-398`） | 不动 | 已具备，C 方案产出的 null 维直接走此分支 |
| 6.2 | 匹配报告/分析中展示用户侧证据引用（可选后置） | 后置 | 不阻塞主链路 |
| 6.3 | 岗位侧同口径证据机制 | 后置 | 本次只做学生侧；岗位画像改造单独排期 |

### G7 前端 —— `frontend/student/src/`

| # | 改动 | 类型 | 说明 / 风险 |
|---|---|---|---|
| 7.1 | 类型定义补 `evidence_refs / snippet / reason` 与 `evidence_pool`（`api/profile.ts`、`GuideParseView.vue` 内联类型） | 修改 | 旧字段可选，类型不破坏现有调用 |
| 7.2 | 六维列表行可展开：展示该维摘句、证据条目标题/文本、打分理由；证据 id 与池内条目对应 | 新增 | `dimensionRows`（`GuideParseView.vue:118-125`）扩字段；雷达与总分离不开 |
| 7.3 | 五层视图与证据池双栏对照，便于人工核对"哪段文本支撑哪层" | 新增 | 复用现有五层渲染 |
| 7.4 | 提交表单随 `dimension_scoring / form_raw` 携带证据池；null 维显示"无证据"，不渲染 0 | 修改 | 现有扁平 `six_dim_scores` 提交逻辑（`GuideParseView.vue:344-358`）保持不变 |

### G8 兜底与状态返回

| # | 故障点 | 兜底动作 |
|---|---|---|
| 8.1 | 入口文本为空 / PDF 抽不出文本 | 前置格式与字数闸门拦截，返回明确 422，不进 LLM |
| 8.2 | 抽取 LLM 失败 / 超时 / JSON 非法 / 校验不过 | 重试 1 次；仍失败 → 整体错误状态，**不静默写空画像**（与现状降级区分，需产品确认是否保留空对象兜底） |
| 8.3 | 某维打分失败 / 越界 / 缺证据 / 引用不存在 | 该维 null 并标注原因，其余维照常；不回退其他供应商 |
| 8.4 | 凭据缺失 / 额度不足 / 模型供应异常 | 网关错误分类记录；启动前检查 key；实验/生产口径下是否切 fallback 供应商按配置执行，错误状态如实返回 |
| 8.5 | 日志与隐私 | 沿用 `log_safe_summary`，不落证据全文到普通日志；快照内证据属业务留存，单独评估 |

### G9 测试与回归

| # | 测试项 | 类型 |
|---|---|---|
| 9.1 | 契约测试：六键齐全、量程/步长、子维平均容差、顶层 null 子维必空、引用 id 闭合 | 新增 |
| 9.2 | 证据一致性：有分必有引用；引用文本能在证据池定位；无证据维为 null | 新增 |
| 9.3 | 抽取保真抽检：结构化后不新增事实、不改写时间/数字/机构；缺失项留空 | 新增（规则 + 人工样本） |
| 9.4 | 兼容测试：旧快照无证据字段读取不报错；扁平 `six_dim_scores` 结构与匹配读取不变 | 新增 |
| 9.5 | 先在 `ab_test/` 跑通 A/B/C 三方对照（成本、耗时、证据数、非空维数、错误率），达标再进生产 | 流程 |

## 4. 建议落地里程碑

| 里程碑 | 内容 | 完成判据 |
|---|---|---|
| M1 契约先行 | G1 数据模型 + 9.1/9.4 契约与兼容测试 | 无行为变化，测试通过，旧结构不报错 |
| M2 抽取服务 | G2 抽取提示词/服务/归一 + 9.3 保真抽检 | 一次调用产出五层 + 证据池，无打分内容 |
| M3 逐维打分 | G3 打分服务/预过滤/闸门 + 9.2 一致性测试 | 六维带证据产出，单维失败隔离 |
| M4 串联与落库 | G4 编排、G5 迁移与快照、G7 前端展示 | 端到端跑通，证据随快照冻结，页面可展开溯源 |
| M5 回归灰度 | G9 全量回归、沙箱三方对照、小流量观察 | 匹配结果不退化；证据可追溯；错误状态明确 |

## 5. 明确不动 / 后置

- 匹配公式 `match_ratio = min(user/job, 1.0)`、向量权重 0.4/0.6、embedding 计算通道；
- 不删除五层结构：五层作为对外画像视图，六维 + 证据作为打分/溯源层叠加；
- 岗位侧画像与打分、旧快照回填、向量召回达标线评估，均单独排期；
- `ab_test/` 沙箱代码不进 git、不干扰主项目（现有隔离保持）。

## 6. 待拍板项（动手前确认）

1. 证据池存储：独立 `evidence_pool_json` 列，还是并入 `five_layers_json`？（清单默认独立列）
2. 打分并发数与重试次数：默认并发 3、重试 1，是否调整？
3. 抽取失败策略：改为硬错误不入库，还是保留现状"空画像静默降级"仅加错误标记？
4. 证据全文是否入快照：可溯源性 vs 快照体积 / PII 留存周期，需定留存与过期策略。
5. 是否保留 A 现状单次链路作为轻量快速通道，与 C 并行一段时间再下线。

## 附录：关键文件锚点（已核对）

- `backend/app/core/resume_agent/schemas.py`：BasicInfo/Intention/Traits/Practice/SoftSkills/HardSkills（30–127）；SubDimensionScores（150–201）；DimensionScoring（204–247）
- `backend/app/core/resume_agent/tools/resume_parser.py`：`_parse_resume` 单次调用 + 失败置空（28–47）
- `backend/app/core/llm/prompts/resume_parsing.py`：抽取+打分混合提示词与 Schema（3–149）
- `backend/app/core/resume_agent/tools/five_layer_mapper.py`：五层映射（8–15）
- `backend/app/core/resume_agent/parse_graph.py`：三节点编排与返回结构（33–76）
- `backend/app/domain/models/profile_snapshot.py`：快照列（21–38）
- `backend/app/domain/services/snapshot_service.py`：扁平六维归一与落库（22–51、87–114）
- `backend/app/core/matching/job_matcher.py`：缺维跳过 + 权重再归一（370–402）
- `frontend/student/src/views/guide/GuideParseView.vue`：六维行（118–125、421–426）；扁平提交（344–358）
