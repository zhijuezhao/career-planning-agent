# C 方案 v2：证据溯源 + 抽取/打分分离（贴合本项目的修订版）

> 状态：**已落地（S1–S14，2026-11-19）**；落地结果与遗留见 §0.5。原 v1 见仓库根 `C方案-证据溯源与抽取打分分离-改动清单.md`（未改动，供对照）。
> 修订依据：逐条核对本仓库当前代码（含 2026-10-26/27 刚落地的 A–K 审计修复、Step 12/13、`ab_test/` 实验台与 4 份实验结果），
> 并对照 `六维拆分打分-方案评估.md`（路线 A/B/C 评估）与 `docs/问题总账-简历画像系统-核对版.md`（P29/P31/P34/P36/P47/P52/N1/N5）。
> 结论先说：**立意正确，但 v1 有 10 处会直接卡住落地或埋雷**；v2 不改立意，改**结构、顺序、契约与验收口径**。

---

## 0. 修订摘要（先看这张表）

| # | v1 说法 | 实际（本仓库核对） | v2 处理 |
|---|---|---|---|
| 1 | 新增 `ExtractedProfile` 与 `ParsedResume` **并存** | 现有链路多处按 `ParsedResume.model_validate(parsed_data)` 再校验：`resume.py::_parse_response_from_stored`、`supplement.py::_profile_text`、以及各处 `map_to_five_layers(ParsedResume...)` 调用 | **不建双根模型**：`ParsedResume` 增可选 `evidence_pool`；抽取产物用内部 dict，只在服务层做轻校验 |
| 2 | 证据池**只落快照**（G5） | 补充重评发生在**快照之前**（resume 级），复用/审计读的也是 `resumes.parsed_data`；只落快照 → 补评与复用拿不到证据 | 证据必须**先落 `parsed_data.evidence_pool`**（JSONB 内嵌，零迁移）；快照列只是冻结副本 |
| 3 | `period` 契约问题列在 G1 1.4 | 它就是 `ab_test` 里 **A 方案失败的直接原因**：`plan_a` 的 `error_msg` 原文是 `practice.work_experiences.1.period Input should be a valid string [type=string_type, input_value=None]`（4 次实验里 3 次复现，1 次通过）→ 说明是**间歇性**契约 bug，生产上就是 P31「单条不合规 → 整单降级」的活样本 | 提为 **M0 独立快修**（1 小时级），先修 + 重跑基线，再谈 7 次调用的收益 |
| 4 | G4.4「旧 7 节点 `graph.py` 是死代码，不动」 | **错的**：产线在用的 3 个节点（`node_extract_pdf / node_parse_resume / node_map_layers`）就从 `graph.py` 导入（`parse_graph.py` 第 7 行）；只有 `build_resume_graph` 7 节点图是死代码（仅 `test_graph.py` 用） | 抽出 `parse_nodes.py` 装 3 个活节点，删 `graph.py` 与 `test_graph.py` 的 7 节点断言（与交接文档「批次 B/C」里的 P52、删死代码合并做） |
| 5 | 新建 `tools/dimension_scorer.py` | 项目**已有**单维打分：`supplement.py::_dimension_block / build_rescore_messages / rescore_dimensions`（只渲一维锚点、单维校验、None=无证据） | 合并为**唯一** `core/resume_agent/dimension_scoring.py`，`supplement.py` 改薄封装；两套实现必然漂移 |
| 6 | 调用 1→7，只写「建议并发 3、重试 1」 | 实测 1 个样本：`total_tokens 7,566 → 28,692`（**3.79×**）、`elapsed 7.1s → 21.7s`（**3.0×**）、输入 token **4.50×** | 加**成本闸门**：模式开关、总 token/时间预算、每日配额、超预算剩维降 no_evidence、一键回滚 |
| 7 | 未提补充面板 | Step 13 补评会写分数；若不补证据 →「有分必有证据」不变式当场破 | 补评产 `source="user_supplement"` 证据；`apply_rescores` 同步写回池 |
| 8 | G9 测试只列新用例 | `conftest.offline_resume_parser` 打的是 `resume_parser._parse_resume`；split 后编排不再调它 → 依赖该替身的一批现有用例会红（基线 1820 条，受影响清单见 §6.2） | 给出替身拆分方案 + 受影响用例清单 + 常绿标准 |
| 9 | 1.5「引用 id 必须存在于证据池」 | `supports_dimensions` 是**启发式标签**，拿它当硬约束会误杀正常分数 | 硬约束=id 存在 + 有分≥1 引用；软约束=标签不匹配记 warning，不改分 |
| 10 | 8.2「抽取失败 → 硬错误不入库（需产品确认）」 | 2026-10-26 审计 B/F 已定口径：失败行先提交再标 `failed`、空画像走 `parsed_blank`+`warning`、错误码分级 | 直接沿用现有口径，不再新增一套状态机 |

---

## 0.5 落地结果（2026-11-19，S1–S14 完成）

执行方式：按用户要求拆成 **S1–S14 小步**，每步完成后停下等审核；每步都带"验收证据"（测试数/数字/产物路径）。

| 步 | 内容 | 结果 |
|---|---|---|
| S1 | `period` 等经历字段允许 null、归一 `""` | 13 字段容错；ab_test 真实失败 payload 复现通过 |
| S2 | A 方案干净基线（6 份真实简历） | **6/6 成功**、无缺维、平均 9,446 tokens / 8.3s |
| S3 | P52 并发防重复解析 | `pg_try_advisory_lock` 专用连接；并发同文件 **409 `RESUME_PARSE_IN_PROGRESS`** + `Retry-After` |
| S4 | 证据契约 | `EvidenceItem`、`ParsedResume.evidence_pool`、`SubDimensionScores` 证据字段（旧数据兼容） |
| S5 | 证据池纯函数 | 归一/去重/上限/挂接校验/引用闭包/补充证据；24 测试 |
| S6 | 死代码清理 | 3 个活节点迁入 `parse_nodes.py`，删 `graph.py`；收集 1989 条无 ImportError |
| S7 | 抽取服务 | `extractor._extract_profile`：1 次调用出五层+证据池、禁出分、失败三分类、PII 安全 |
| S8 | A/C 对照（6 份） | C 平均 token **0.89×**、墙钟 **1.63×**、**35/36 维有分**、155 条证据、0 硬违规、0 错误 |
| S9 | 生产单维打分器 | `dimension_scoring.py`（单维锚点+全局概要、并发 3、45s、仅调用重试、顶层分修复、证据闸门）；补评改薄封装 |
| S10 | 编排接线 | `RESUME_SCORING_MODE`（`single` / `split`，默认 split）；4/3 节点；部分维失败 200+warning |
| S11 | 快照冻结证据 | 迁移 `a9c1e3f5b7d2`（`evidence_pool_json`）；稳定序去重 |
| S12 | 前端 | 六维可展开"依据"、无证据显示、提交稳定序证据 + `scoring_mode` |
| S13 | 全量回归 | **1907 passed / 128 skipped / 0 failed**；ruff 绿；双端 build；数据清理（岗位 1–83） |
| S14 | 文档 | 本文件 + 审计/Step13/总账同步 |

**关键产物**
- 代码：`core/resume_agent/{evidence.py,dimension_scoring.py,parse_nodes.py}`、`core/llm/{json_utils.py,prompts/resume_extraction.py}`、`tools/extractor.py`、`utils/advisory_lock.py`
- 迁移：head `a9c1e3f5b7d2`（证据列）
- 实验数据：`ab_test/results/s2_baseline_final_*.json`、`s8_compare_final_*.json`
- 回滚：`RESUME_SCORING_MODE=single`（一次改 env，无需回滚代码）

**遗留（下一批）**
1. **分数校准**：S8 只有 6 份单次样本；职业匹配度/基础资质出现 ±2.5 的逐维漂移，需 N≥20 + `calibrate_rubric` 后再决定是否长期默认 split；
2. **真实上传链路**未用真实 LLM 端到端跑过（开发后端 `.env` 无 deepseek key；沙箱已用同一抽取器/打分器验证）；
3. 岗位侧证据化未做（v2 明确后置）；
4. 旧快照/`single` 模式无证据，前端按"无证据"展示，不回填。

> 附录的行号是 v2 写作时的快照；S1–S13 之后部分行号已漂移，按**函数名/模块名**检索即可。

---

## 1. 评定：这份方案对当前项目「对不对」

| 维度 | 评价 | 依据 |
|---|---|---|
| 需求匹配 | 🟢 高 | v1 的三个目标正好打在项目最贵的两个痛点上：**P29 宁缺毋滥未固化**（没有"有分必有证据"的校验）、**P31 失败整单降级**（一条 ValidationError 六维全空） |
| 技术方向 | 🟢 对 | 与 `六维拆分打分-方案评估.md` 结论一致：抽取/打分分离 + 单维失败隔离是真实收益；`ab_test` 的 B 方案已跑出 6/6 非空维 + 26 条证据引用 |
| 可落地性 | 🔴 v1 不可直接执行 | 双根契约、证据只落快照、graph.py 判断错、缺测试迁移、缺成本闸门 —— 任何一条都会让执行卡住或返工 |
| 成本 | 🟠 需正视 | 3.79× token、3.0× 墙钟（单样本）；当前解析超时预算 150s 够用，但**额度消耗是产品级决策**，不能藏在"待拍板"里 |
| 与既有决策一致性 | 🟠 部分冲突 | v1 的 8.2 与已落地的 `parsed_blank/warning/错误码` 口径冲突；v1 的"五层 + 证据池"双投影未处理漂移风险 |

**一句话**：不是"该不该做"的问题，是"怎么做才不会把 Step 12/13 的成果推倒重来"的问题。v2 的原则是**在现有链路上叠加，不替换**。

---

## 2. 项目痛点 → 本方案的落点（每个改动都要对得上号）

| 痛点（来源） | 现状 | 本方案怎么解 | 验收 |
|---|---|---|---|
| **P29 宁缺毋滥未固化** | 提示词要求 null，但"有分无证据"**无任何后验校验**，模型编造不可识别 | 打分结果必须引用证据池 id；服务层闸门：有分≥1 引用、引用必须闭合；违规维置 null | 单测 + 抽检样本 0 编造 |
| **P31 单条不合规 → 整单降级** | `resume_parser.py` 捕获 JSON/校验错误 → `ParsedResume()` 全空 | 拆成 1 抽取 + 6 打分；**单维失败只影响该维**（status=failed），其余照常 | 注入单维坏 JSON，断言其余 5 维有分 |
| **P36/P34 缺维定义与入库** | 已由 Step 13 解决（null + 声明 + 闸门） | 本方案只**消费**该口径：无证据 → null → 自动进 gaps 面板；不新增语义 | 复用 `test_portrait_gaps` |
| **P47 空六维污染匹配** | 已修（快照闸门 + 缺维跳过） | 证据闸门让 null 更可信（null 有明确原因：无证据/失败/声明缺失） | 匹配侧不改公式（G6） |
| **P52 并发重复解析** | 无锁，两个并发同文件双跑 | 本方案**放大成本**，必须与 P52 一起做（M0 顺带加 advisory lock 或唯一约束），否则并发下 7 次调用变成 14 次 | 并发 2 请求同文件只落 1 条解析 |
| **N1 坏结果被 content_hash 固化** | 已修（只复用 parsed，不复用 blank/failed） | 复用条件再加一条：`scoring_mode` 与 `prompt_version` 一致，否则重算 | 改提示词版本后旧结果不复用 |
| **N5 老数据不可重解析** | `resumes.raw_text` 已落库（本轮 H） | 证据抽取可直接吃 `raw_text`，新增 `POST /resume/{id}/reparse`（后置，但契约先留） | 老简历可重跑 |
| **Step 13 补充面板** | 补评只写分数 | 补评写分数 + 合成证据；`apply_rescores` 同步池 | 补评后该维 evidence_refs 非空 |
| **测试可重复（1820 用例）** | `offline_resume_parser` 打单函数 | 替身拆成 `offline_extractor + offline_scorer`，保留旧替身给 single 模式 | 全量绿 |
| **成本/超时** | 单次 35–40s、150s 解析预算 | 预算内并发 3（实测 21.7s）；超预算剩维降级；每日配额可选 | 压测 p95 < 150s |

---

## 3. 修订后的设计（v2 核心）

### 3.1 数据契约（`backend/app/core/resume_agent/schemas.py`）

```python
class EvidenceItem(BaseModel):
    id: str                       # 抽取: p1..pN；补充: supp:<维>:<轮次>
    type: Literal["work","project","course","cert","education","intention","soft","other"]
    title: str = ""
    text: str                     # 原文摘述，≤120 字；不做形容词结论
    skills: list[str] = Field(default_factory=list)
    supports_dimensions: list[str] = Field(default_factory=list)  # 用 DIMENSION_ORDER 白名单过滤
    source_layer: str | None = None   # 来自五层哪一块（project:0 / work:1 / intention …）
    source: Literal["resume","user_supplement"] = "resume"

class SubDimensionScores(BaseModel):
    score: float | None = None
    sub_dimensions: dict[str, float | None] = Field(default_factory=dict)
    # 以下全部可选：旧快照/旧解析结果反序列化不受影响
    evidence_refs: list[str] = Field(default_factory=list)
    snippet: str | None = None
    reason: str | None = None
    status: Literal["ok","no_evidence","failed","declared_absent"] = "ok"
    model: str | None = None

class ParsedResume(BaseModel):
    ...  # 现有六层不变
    evidence_pool: list[EvidenceItem] = Field(default_factory=list)
```

**关键决定（与原清单不同）**：

1. **不新增 `ExtractedProfile` 根模型**。抽取服务返回 dict（`basic_info` + 五层 + `evidence_pool`），服务层用 `ParsedResume` 的子集轻校验后，**统一合并成 `ParsedResume`** 落库。理由：现有 `_parse_response_from_stored`、`supplement`、`five_layer_mapper` 都按 `ParsedResume` 读 `parsed_data`，双根模型要写 3 处转换 + 2 处兼容，等于把"能跑"的路换成"需要证明能跑"的路。
2. **`period` 统一 `str | None` + validator 归一 `""`**（`CampusExperience/WorkExperience/Project/Competition`；`Education.period` 已一致）。这是 M0 的独立快修，**先于**本方案任何结构改动。
3. `status` 与 `model` 只用于排障/前端提示，**不参与匹配**；`_six_dim_scores()` 仍只取 `score`，扁平结构不变。

### 3.2 证据池规则（新增 `core/resume_agent/evidence.py`，纯函数）

| 规则 | 内容 | 违反时 |
|---|---|---|
| 池内唯一 | id 去重、保序 | 丢弃重复 |
| 字段合法 | type 枚举、`text` 非空、`skills/supports` 归一 | 丢弃该条 |
| 维度白名单 | `supports_dimensions ∩ DIMENSION_ORDER` | 过滤，不丢条目 |
| 池上限 | ≤40 条（按"覆盖维数 + 五层挂接"优先保留） | 超出截断并记 warning |
| 挂接校验 | `source_layer` 给出时，必须能在五层里找到非空内容 | 清空该字段（**不丢条目**）+ warning |
| 闭包（硬） | 有分维度 ≥1 引用，且引用 id 都在池内 | 该维 `score=None, status="failed"`，其余维不动 |
| 标签一致（软） | 引用条目的 `supports_dimensions` 是否含该维 | 记 `label_mismatch`，**保留分数** |
| 补充证据 | `source="user_supplement"`，`supports=[dim]`，id `supp:<dim>:<n>` | — |

> 为什么硬/软分层：`supports_dimensions` 是模型打的启发式标签，拿它当硬闸门会误杀"标签漏打但确实相关"的证据；而"引用不存在的 id"是**编造**，必须硬拦。这是 P29 的准确落点。

### 3.3 抽取（新增 `core/resume_agent/tools/extractor.py`）

- **一次 LLM**：`basic_info` + 五层槽位 + `evidence_pool`；**不挂量表**，只挂六维"一句话语义"（≤6 行，用于 `supports_dimensions`）。
- 语义保真条款写进提示词：摘述不改时间/机构/角色/数字；原文没有的内容留空；禁止评价词与"学习能力强"式结论。
- 输出上限：evidence ≤40、`text` ≤120 字；`source_layer` 用固定枚举（`work:0`、`project:1`、`competition:0`、`education`、`cert`、`intention`、`soft`）。
- 宽松 JSON 解析：把 `ab_test/runner/common.py::parse_json_lenient` 提到生产 `core/llm/json_utils.py`（沙箱代码不进 git 的约束保持，只是**逻辑**迁入）。
- 失败分类：`json_invalid / schema_invalid / provider_error / timeout`；日志只用 `log_safe_summary`（长度 + 指纹，审计 G 口径）。
- **备选（抽取不稳定时回退）**：证据池由五层**本地规则派生**（零 LLM、零漂移、可单测），代价是 `supports_dimensions` 标签变粗。此备选写进设计，作为 M2 的降级阀。

### 3.4 打分（新增 `core/resume_agent/dimension_scoring.py`，**唯一实现**）

- 从 `supplement.py` 迁入：`_dimension_block(dim)`（只渲一维锚点）、打分手则、`SubDimensionScores` 校验；扩展输入为"本维证据 + 全局概要"。
- 每维输入 = ①本维证据（`supports_dimensions` 预过滤）②全局概要（`build_portrait_text(five_layers)` ≤800 字）③打分手则 + 该维锚点。
  > 全局概要是必要的：成长潜力/职业匹配度是"弱源维度"，只喂本维证据会逼模型编造（评估文档 D1/B4）；用概要而非全文，控制 token。
- 并发 3；单维超时 = `min(45s, 剩余预算)`；重试 1 次**仅** provider/429/5xx/timeout；**校验失败不重试**（重试不会变好，只烧钱）。
- 校验闸门顺序：量程/步长 → 顶层 null 与子维一致 → 子维等权平均 ±0.15 → 证据闭包 → status 归一。
- 返回 `{dim: SubDimensionScores}`；`total_dim_score` 沿用现有派生规则（非空等权平均）。
- **补评复用**：`rescore_dimensions(dims, parsed_data, items)` 改为"构造 `user_supplement` 证据 → 调本模块"的薄封装；`apply_rescores` 写分数时**同步把合成证据并入 `evidence_pool`**。

### 3.5 编排（`parse_graph.py` + 新增 `parse_nodes.py`）

```
extract_pdf → extract_profile → score_dimensions → map_layers
```

- 把 `node_extract_pdf / node_parse_resume(改 extract_profile) / node_map_layers` 从 `graph.py` 搬进 `parse_nodes.py`；删 `graph.py` 与 `test_graph.py` 的 7 节点断言（改测 `parse_graph` 的 4 节点 + 图行为）。
- 保留 `resume_parser._parse_resume`（single 模式实现，也是回滚通道与现有测试的替身目标）。
- `ParseState` 增：`evidence_pool`、`scoring_mode`、`scoring_meta`（calls/tokens/violations）、`warnings`。
- `parse_resume_only()` 返回增 `evidence_pool`、`scoring_meta`；其余键不变（调用方零改动）。

### 3.6 落库（resume / snapshot / 前端）

| 位置 | 改动 | 迁移 | 说明 |
|---|---|---|---|
| `resumes.parsed_data` | 增 `evidence_pool` + 每维证据字段（JSONB 内嵌） | **无** | 补评/复用/审计都读得到；`supplement_json` 的 round 记录 evidence ids |
| `profile_snapshots` | 新列 `evidence_pool_json JSONB NULL` | 1 个可空列 | 冻结副本；旧快照为 null，读取侧按 `[]` 处理 |
| `profile_snapshots` | `rubric_version`（已有）+ 冻结 `scoring_mode` / `prompt_version`（写入 `form_raw_json` 即可，**不加列**） | 无 | 便于"这批分按哪版提示词/模式打的" |
| `snapshot_service` | `evidence = form.get("evidence_pool") or []` 落列；`six_dim_scores_json` 保持扁平 | 无 | 匹配读取路径不动 |
| 前端 `GuideParseView.vue` | 提交 form 增 `evidence_pool`；六维行可展开看 snippet/reason/引用条目；null 维显示"无证据" | 无 | `dimensionRows`（≈118 行）扩字段；雷达/总分不动 |
| 前端 `api/profile.ts` | 类型补 `evidence_refs/snippet/reason/evidence_pool/status` | 无 | 全部可选，不破坏现有调用 |

> **去重注意**：快照去重比较 `form_raw_json == form_raw`。加 `evidence_pool` 后必须**稳定排序**（按 id 字典序）再提交，否则同一画像每次点击都"看起来不一样"→ 重复建快照。

### 3.7 失败与健康口径（沿用已落地口径，不另起一套）

| 场景 | HTTP | resume.status | 响应 | 备注 |
|---|---|---|---|---|
| PDF 无文本 | 422 `RESUME_EMPTY_TEXT` | 不建行 | — | 已有 |
| 抽文本/解析超时 | 504 `RESUME_PARSE_TIMEOUT` | `failed`（行已提交） | 错误码 | 已有（审计 F） |
| 抽取硬失败（JSON/校验/provider） | 502 `RESUME_PARSE_FAILED` | `failed` | 错误码 | 复用 `_mark_resume_failed` |
| 抽取成功但零证据/零分 | 200 | `parsed_blank` | `warning` | 已有（审计 B） |
| 部分维失败/无证据 | 200 | `parsed` | `warning`（"N 维未评分，可去补充"）+ null 维 | 新；不 5xx |
| 全维失败但有五层 | 200 | `parsed` | `warning` | 新；走补充面板 |
| single 模式 | 同今天 | 同今天 | 无证据字段 | 回滚通道 |

### 3.8 成本与可观测（v1 缺失）

- **模式开关**：`RESUME_SCORING_MODE=single|split`（默认 `split`，一键回滚；`_parse_health`/错误码/闸门共用）。
- **预算**：全程 150s（已有 graph 超时）；每维 45s；单次总 token 预算 40k，超出 → 剩余维 `no_evidence`（不失败整单）。
- **配额（可选）**：每用户每日 split 次数上限，复用本轮 `core/rate_limit.py`。
- **日志字段**：`scoring_mode / calls / token_in / token_out / dims_ok / dims_failed / evidence_count / violations / elapsed_ms`，**不落证据正文**。
- **不引 Prometheus**：项目当前无指标基建（审计已列为后置），先用结构化日志 + `ab_test` 对照。

---

## 4. 改动清单（v2，可直接派工）

### G0 前置：先把"假对照"修掉（0.5 天，不改流程）

| # | 文件 | 改动 | 验收 |
|---|---|---|---|
| 0.1 | `schemas.py` | `period` 改为可空（`str` → 允许 `None`）+ validator 归一 `""`（4 个模型） | 旧结果可 validate；`ab_test` A 不再 ValidationError（实测报错：`work_experiences.1.period None`） |
| 0.2 | `tests/test_core/test_resume_schemas.py` | 加 null period 用例（含 education 对齐） | 新用例绿 |
| 0.3 | `ab_test/runner/plan_a.py` 重跑 4–6 份样本 | 取得修 bug 后的 A 基线（token/耗时/非空维/校验失败率） | 基线入库 `results/` |
| 0.4 | P52 并发锁（与批次 B 合并） | 同 `(user_id, content_hash)` 只允许一条在解析（advisory lock / 唯一约束） | 并发 2 请求只跑 1 次 |

### G1 契约（不动行为）

| # | 文件 | 改动 |
|---|---|---|
| 1.1 | `schemas.py` | 新增 `EvidenceItem`；`ParsedResume.evidence_pool`；`SubDimensionScores` 增 5 个可选字段（含 status/model） |
| 1.2 | `schemas.py` | 兼容校验：`evidence_refs` 只允许字符串、`status` 枚举；**不在 pydantic 层做闭包**（闭包在服务层，便于带 id 报错） |
| 1.3 | `tests` | 旧 `parsed_data`（无 evidence_pool）round-trip；`ParsedResume.model_validate` 不因新字段炸 |

### G2 证据池（纯函数 + 单测）

| # | 文件 | 改动 |
|---|---|---|
| 2.1 | 新 `core/resume_agent/evidence.py` | `normalize_pool()` / `validate_refs()` / `merge_pool()` / `from_supplement(dim, payload, round_no)` / 稳定排序 |
| 2.2 | 新 `tests/test_core/test_evidence.py` | 去重/白名单/池上限/挂接校验/闭包/软标签/补充证据 |

### G3 抽取

| # | 文件 | 改动 |
|---|---|---|
| 3.1 | 新 `core/resume_agent/tools/extractor.py` | 抽取提示词 + 服务 + 失败分类 + `raw_text` 入口 |
| 3.2 | 新 `core/llm/json_utils.py` | 从 `ab_test` 迁入 `parse_json_lenient`（生产复用，沙箱代码不进 git） |
| 3.3 | `tests` | 宽松 JSON、字段归一、池上限、`provider_error` 分类 |

### G4 单维打分（合并现有实现）

| # | 文件 | 改动 |
|---|---|---|
| 4.1 | 新 `core/resume_agent/dimension_scoring.py` | 迁移 `_dimension_block/build_rescore_messages/rescore_dimensions`；新增证据输入 + 全局概要 + 并发/重试/预算 |
| 4.2 | `supplement.py` | 改薄封装：构造 `user_supplement` 证据后调新模块；删除重复提示词 |
| 4.3 | `tests` | 量程/步长/平均/闭包/单维失败隔离/校验失败不重试/补评证据 |

### G5 编排 + 死代码清理

| # | 文件 | 改动 |
|---|---|---|
| 5.1 | 新 `core/resume_agent/parse_nodes.py` | 迁入 3 个活节点；`node_parse_resume` → `node_extract_profile` |
| 5.2 | `parse_graph.py` | 4 节点编排 + 返回增 evidence/scoring_meta；`parse_resume_only(raw_text=...)` 保持（审计 D） |
| 5.3 | 删 `core/resume_agent/graph.py`；改 `tests/test_core/test_graph.py` | 7 节点图死代码移除（与交接文档批次 B/C 合并） |
| 5.4 | `resume.py` | `scoring_mode` 分流（single 仍走 `resume_parser`）；部分失败 warning 汇总 |

### G6 落库

| # | 文件 | 改动 |
|---|---|---|
| 6.1 | 新迁移 | `profile_snapshots.evidence_pool_json JSONB NULL`（down 可回滚；不回填） |
| 6.2 | `snapshot_service.py` | form 的 `evidence_pool` 落列；扁平六维不变；记录 `scoring_mode/prompt_version` |
| 6.3 | `resume.py` | 上传/补评把证据写进 `parsed_data`；`_parse_response_from_stored` 原样返回证据 |

### G7 前端（最小面）

| # | 文件 | 改动 |
|---|---|---|
| 7.1 | `api/profile.ts` | 类型扩展（可选字段） |
| 7.2 | `GuideParseView.vue` | 六维行展开：snippet + reason + 引用条目；null 显示"无证据"；提交带 `evidence_pool`（稳定排序） |
| 7.3 | `tests`（前端） | `pnpm build`（含 vue-tsc）必须过；不新增 UI 测试框架 |

### G8 兼容与回归（v1 只有一句"兼容测试"）

见 §6 清单，逐文件列到可勾选。

### G9 观测

| # | 改动 |
|---|---|
| 9.1 | 结构化日志字段（§3.8）+ `_parse_health` 增加"证据覆盖率"指标（仅日志，不入库） |
| 9.2 | 可选：`scripts/report_resume_scoring.py` 统计近 7 天 split 模式 success/null/证据数 |

---

## 5. 里程碑（含工期与回滚点）

| 里程碑 | 内容 | 工期 | 完成判据 | 回滚 |
|---|---|---|---|---|
| **M0** | G0（period 修复 + A 基线重跑 + P52 锁） | 0.5–1 天 | A 校验失败率 0；基线数据入库 | 只是 bug 修复，无需回滚 |
| **M1** | G1 契约 + G2 证据池 + G5.3 死代码清理 | 1–1.5 天 | 全量绿；无行为变化 | revert |
| **M2** | G3 抽取（先不接产线，脚本跑通） | 1–2 天 | 样本抽检：抽取不新增事实；证据 20–40 条 | 不接产线即无影响 |
| **M3** | G4 打分合并（补评先切过来） | 1–2 天 | 补评仍绿；单维失败隔离；闭包生效 | 切回旧 `rescore_dimensions` |
| **M4** | G5 编排 + G6 落库 + G7 前端 | 2 天 | 端到端：解析→证据→快照→展开可见 | `RESUME_SCORING_MODE=single` 一键回滚 |
| **M5** | G8 全量回归 + G9 观测 + 灰度 | 1 天 | 1820+ 用例绿；p95<150s；成本达标线 | 回滚到 single 模式 |

> 关键次序：**先 M0 修 A，再决定 C**。如果修完 period 后 A 在 20+ 样本上"六维基本可用、校验失败率 0"，那么 C 的增量价值只剩"证据溯源 + 单维失败隔离 + 提示词可迭代"，**不一定值得默认全量 7 次调用**——可以把 C 做成"深度模式/确认画像时"或按维度拆（评估文档路线 A 阶段三）。这条判断必须用数据做，不能用一次含 bug 的实验做。

---

## 6. 测试与回归（v1 缺失，v2 补全）

### 6.1 测试替身迁移（最关键）

```python
# conftest.py 现状：patch resume_parser._parse_resume（single 模式唯一入口）
# v2 拆成两个替身 + 一个编排替身：
offline_extractor  → patch resume_agent.tools.extractor._extract_profile
offline_scorer     → patch resume_agent.dimension_scoring.score_dimension
offline_split_parse→ patch parse_graph 内部编排（快速路径，不跑 7 次）
# 旧 offline_resume_parser 保留：给 RESUME_SCORING_MODE=single 的用例
```

- 确定性产出：沿用 `FAKE_PARSED_RESUME` 的六维分，另加 `FAKE_EVIDENCE_POOL`（≥6 条，覆盖六维，`text` 唯一）。
- 断言口径：现有用例断言"六维有分/状态 parsed"，替身保证一致；新增证据断言只在新用例里。

### 6.2 受影响用例清单（改完必须逐条勾）

| 文件 | 影响点 |
|---|---|
| `tests/conftest.py` | 替身拆分（见上） |
| `tests/test_api/test_resume.py` | 状态/错误码/超时/限流/raw_text + 新证据断言 |
| `tests/test_api/test_resume_api.py` | 上传响应字段 |
| `tests/test_api/test_e2e_business_chain.py` | 端到端链路 |
| `tests/test_api/test_profile_snapshot.py` | 快照冻结（evidence 列）、任务落库 |
| `tests/test_api/test_portrait_gaps.py` | 补评证据（J/K 用例扩展） |
| `tests/test_core/test_parse_graph.py` | 4 节点编排 + skip_extract |
| `tests/test_core/test_graph.py` | 删除/改测（死代码移除） |
| `tests/test_core/test_visualization.py` / `test_report_records.py` | 响应结构兼容 |
| 新增 `test_evidence.py` / `test_dimension_scoring.py` / `test_extractor.py` | 见 G2/G3/G4 |

### 6.3 常绿标准

- `python -m pytest -q` 全绿（当前基线 **1820 passed / 128 skipped**，不能低于）；
- `ruff check app tests scripts` 全绿；
- `pnpm build`（student/admin）全绿；
- 迁移 `alembic upgrade head` + `downgrade -1` 往返成功。

---

## 7. `ab_test` 三方对照（v1 只说"跑 A/B/C"，v2 定口径）

- 现状：`ab_test/runner` 有 `plan_a.py`（单次）、`plan_b.py`（抽取+6 打分，≈本方案打分段）。
- **沙箱 B 的校验不能照搬到产线**：`plan_b._valid_score()` 的步长判断是 `round(v,1) == round(v,1)`（恒真，等于没校验），且没有单维超时/重试；产化必须用 `schemas._ensure_tenth` + 服务层闸门 + 超时预算。
- 新增 `plan_c.py` = **plan_b 打分** + **五层抽取** + 生产契约校验（`evidence.py` + `SubDimensionScores`），即"产线形态"。
- 指标（沿用 `README.md` 口径）+ 新增：`label_mismatch 率`、`闭包失败率`、`预算超时次数`、`人工抽检一致率`（每维 10 条）。
- 样本：≥20 份真实简历（覆盖：无实习、跨专业、留学、竞赛型、扫描件退化）；每份 3 次重复（看跨调用漂移）。
- 验收线（建议）：
  - 证据可指认率 ≥95%（人工抽检：摘句确在原文有依据）；
  - 有分无证据 = **0**；
  - 单维失败隔离 100%；
  - 总 token 增幅 ≤5×、p95 墙钟 ≤120s（留 30s 给网关波动）；
  - 六维总分与 A 的差值 ≤1.0（不要求相同，但**不能整体漂移**）。

---

## 8. 待拍板（v1 的 5 项 + v2 新增，均给推荐）

| # | 决策 | 推荐 | 不选的后果 |
|---|---|---|---|
| 1 | 证据池落点 | **`parsed_data.evidence_pool`（必落）+ 快照 `evidence_pool_json`（冻结副本）** | 只落快照：补评/复用/审计拿不到证据，补评后不变式破 |
| 2 | 五层与证据池的关系 | **一次抽取同时产出，`source_layer` 强制挂接 + 本地一致性检查**；抽取不稳定时回退"本地派生证据" | 物理分六层会切碎经历（评估文档 D1）；完全本地派生标签变粗 |
| 3 | 打分调用方式 | **6 次逐维（已验证 21.7s / 6 维非空）**；若成本不可接受，降为"1 抽取 + 1 统一打分"（评估路线 A 阶段二），证据字段不变 | 一次统一打分：失去单维失败隔离与按维迭代 |
| 4 | 默认模式 | **`split` 默认 + `single` 回滚通道**；上线首周观察成本与 null 率，必要时改为"确认画像时深度打分" | 只有 split：成本不可控；只有 single：永远拿不到证据 |
| 5 | 抽取失败策略 | **沿用现有**：失败行标 `failed` + 502；零证据走 `parsed_blank` + warning | 新造状态机会与 A–K 口径打架 |
| 6 | 证据是否永久留存 | **随 resume/snapshot 留存**（与 `raw_text` 同口径），不新增 TTL；清理脚本已有参数可扩展 | 新增 TTL 需要定留存策略，产品未定前不要引入两套规则 |
| 7 | 岗位侧是否跟随 | **本期不动**（只保证 rubric 同源可比） | 两侧同时改，回归面翻倍 |
| 8 | 是否保留 A 作为快速通道 | **保留**（`single`），但默认 `split`；A 的 bug 先修（M0） | 删 A = 没有回滚通道 |

---

## 9. 与原清单的结构对照（评审用）

| 原清单 | v2 | 变化 |
|---|---|---|
| G1 契约（含 ExtractedProfile） | G1 | 去掉双根模型；`period` 提到 G0；证据落点前移 |
| G2 抽取 | G3 | 加池上限/挂接校验/失败分类；宽松 JSON 迁生产 |
| G3 逐维打分 | G4 | 合并 `supplement` 现有实现；加全局概要/预算/重试策略 |
| G4 编排 | G5 | 增加 `parse_nodes.py` 与死代码删除（原"不动"是错的） |
| G5 落库 | G6 | 证据先落 resume，再冻结快照；去重稳定性 |
| G6 匹配 | G6（不动） | 不变 |
| G7 前端 | G7 | 收敛为最小面（展开 + 提交带证据） |
| G8 兜底 | §3.7 | 全部对齐已落地错误码/状态，不新造 |
| G9 测试 | G8 + §6 | 补测试替身迁移与 10 个受影响文件 |
| — | G0 | 新增：period 快修 + A 基线重跑 + P52 并发锁 |
| — | G9 | 新增：结构化观测 |
| §6 待拍板 5 项 | §8 | 扩到 8 项，全部给推荐 |

---

## 附录：关键锚点（2026-10-27 核对，行号为约数）

- `backend/app/core/resume_agent/schemas.py`：`_ensure_tenth`(13)、`CampusExperience/WorkExperience/Project/Competition.period`(≈69/78/87/97)、`SubDimensionScores`(150)、`DimensionScoring`(204)、`ParsedResume`(130)
- `backend/app/core/resume_agent/tools/resume_parser.py`：`_parse_resume`（single 模式，保留）
- `backend/app/core/llm/prompts/resume_parsing.py`：`render_rubric("candidate")` 全量挂载 + 抽取/打分混合 Schema（≈3–141）
- `backend/app/core/dimensions/rubrics.py`：`render_rubric(side)`(571)、`RUBRIC_VERSION`(38)
- `backend/app/core/resume_agent/supplement.py`：`_dimension_block`(163)、`build_rescore_messages`(185)、`rescore_dimensions`(239)、`apply_rescores`(296)
- `backend/app/core/resume_agent/parse_graph.py`：`build_parse_graph`(25)、`parse_resume_only`(44，含 `raw_text`/`skip_extract`)
- `backend/app/core/resume_agent/graph.py`：3 个**在用**节点（extract_pdf/parse_resume/map_layers）+ `build_resume_graph` 死代码（仅 `test_graph.py`）
- `backend/app/api/v1/resume.py`：错误码（49–56）、`_resume_error`(59)、`_mark_resume_failed`(≈67)、`_parse_health`(84)、`_parse_response_from_stored`(105)、上传(131)、gaps(410)、补评(423)
- `backend/app/domain/services/snapshot_service.py`：`_six_dim_scores`(22)、`create_profile_snapshot`(≈54)
- `backend/app/core/matching/job_matcher.py`：缺维跳过 + 权重归一（≈369–421）
- `backend/app/config.py`：`resume_max_pages`、`resume_extract_timeout_seconds`、`resume_parse_timeout_seconds=150`、`resume_upload_rate_*`
- `ab_test/runner/plan_a.py` / `plan_b.py`（`_valid_score` 步长校验恒真，产线不可照搬）/ `common.py`（含 `parse_json_lenient`）、`results/20261115-172517-f9b0db.json`（7 次调用实测：token 3.79×、墙钟 3.0×；A 的 ValidationError 原文见 `plan_a.calls[0].error_msg`）
- `frontend/student/src/views/guide/GuideParseView.vue`：`dimensionRows`(118)、六维行(421)、提交 form(334–362)
- `frontend/student/src/api/profile.ts`：`uploadResumeForParse`(≈163)、证据/类型扩展点(≈40–75)
- 测试替身：`backend/tests/conftest.py::offline_resume_parser`(≈348)
