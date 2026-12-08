# Step 13：缺失维度闸门与补充面板（落地记录）

> 日期：2026-10-26
> 前置：Step 12（六维十分制 + 缺证据 `null` + 缺维跳过）已落地
> 结论：**已落地并通过测试**（新增 28 个用例；后端全量见 §5）

---

## 1. 用户拍板的四条规则

| 决策 | 落地方式 |
|---|---|
| 允许存草稿，留着用户回填 | `PUT /profile` **不拦**；只在 `POST /profile/snapshot` 拦（同步 422） |
| 「确实没有」用**选项**表达，不让用户填 | 每个缺失维度下发一个勾选项（`declared_absent_label`），值是**枚举** `portrait_absent: [维度]`，不调模型 |
| 重评分只补缺失维（方案 B） | `POST /resume/{id}/supplement` 只对"用户这次填了的缺失维"调一次 LLM；已有分数一个字都不动 |
| 解析页内分步面板 | `GuideParseView.vue` 内嵌 `<section class="gap-panel">`，不加路由 |

---

## 2. 新增/改动

### 后端

| 文件 | 内容 |
|---|---|
| `app/domain/services/portrait_gate.py`（新） | 完整性判定唯一真相：`flat_scores`（只认 1–10 合法分）、`declared_absent`、`evaluate` → `PortraitStatus{scored, declared_absent, missing, complete, blank}`、`merge_declared_absent`。**纯函数**，接口/闸门共用 |
| `app/core/resume_agent/gap_fields.py`（新） | 每个维度"要填什么"的数据（layer / hint / fields / widget），前端按它渲染 |
| `app/core/resume_agent/supplement.py`（新） | `merge_supplement`（把用户内容并回 `ParsedResume` 形状）、`rescore_dimensions`（只给指定维打分，提示词只含这些维锚点）、`apply_rescores`（写回 + 重算 total） |
| `app/schemas/portrait.py`（新） | `PortraitGap` / `PortraitGapsResponse` / `SupplementRequest` / `SupplementResponse` |
| `app/api/v1/resume.py` | `GET /resume/{id}/portrait-gaps`、`POST /resume/{id}/supplement`（含 `supplement_json` 逐轮审计） |
| `app/api/v1/profile.py` | `POST /profile/snapshot` 加闸门：缺维 → 422 `{code: PORTRAIT_INCOMPLETE, blank, missing, scored, message}`；`blank` 时提示"可能是扫描件，请换可复制文字的 PDF" |
| `app/domain/models/resume.py` | 新增 `supplement_json`（用户补充**不进** `parsed_data`，那是模型原始输出） |
| `alembic/.../d8f1b2c3e4a5_*` | `resumes.supplement_json`（nullable，可 downgrade） |

### 前端

| 文件 | 内容 |
|---|---|
| `api/profile.ts` | `getPortraitGaps` / `submitSupplement` + 类型 `PortraitGaps` / `PortraitGap` / `GapField` / `SupplementResult` |
| `views/guide/GuideParseView.vue` | 新增补充面板（按 `fields`/`widget` 渲染，`entry_fields` 渲染多输入）、`loadGaps`（进页面即拉）、`submitSupplement`；快照 422 时自动弹出面板并刷新清单；`errorMessage` 支持对象型 detail |

---

## 3. 关键语义（这套规则以后别再改回去）

1. **缺 ≠ 低分**：`null` 是"没有证据"，0 不合法（量程 1–10）。把缺失当 0 分会让"没实习的应届生"被判成能力为零。
2. **"暂时没有"是有效回答**：允许入库（否则等于逼用户编造），但该维**不参与匹配**（Step 12 的 `dimension_skipped`）。
3. **声明与分数可以并存**：先勾"暂时没有"、后来又补了内容 → 以分数为准，声明保留（用于解释"为什么当初缺"）。
4. **六维全空且无任何声明 = blank**：这是解析失败/扫描件的信号，不该让用户手工填六维，应引导重传。
5. **补评只碰缺失维**：用户改过的五层内容不会因为一次补充被整份重解析覆盖。

---

## 4. 接口契约（给前端/后续开发）

```http
GET /api/v1/resume/{id}/portrait-gaps
→ 200 {
  "resume_id": 12, "complete": false, "blank": false,
  "scored": {"专业技术能力": 6.0, ...},
  "declared_absent": ["通用软素质"],
  "missing": [{
    "dimension": "实践经验背景",
    "layer": "practice",
    "hint": "实习/项目/竞赛经历：做了什么、担任什么角色、有什么结果",
    "fields": [{"key": "entries", "label": "实践经历（可多条）", "widget": "entries",
                "entry_fields": [{"key": "name", "label": "名称（公司/项目/竞赛）"}, ...]}],
    "declared_absent_label": "暂时没有这个维度的信息（匹配时该维不计入）"
  }],
  "rubric_version": "2026-10-25.1"
}

POST /api/v1/resume/{id}/supplement
{ "items": {"实践经验背景": {"entries": [{...}]}},
  "declared_absent": ["通用软素质"] }
→ 200 { ...同上, "five_layers": {...}, "dimension_scoring": {...}, "rescored": ["实践经验背景"] }

POST /api/v1/profile/snapshot   # 缺维时
→ 422 {"detail": {"code": "PORTRAIT_INCOMPLETE", "blank": false,
                  "missing": ["通用软素质"], "scored": {...},
                  "message": "画像还缺 1 个维度：通用软素质"}}
```

---

## 5. 验收

| 项 | 结果 |
|---|---|
| 新增用例 | `tests/test_core/test_portrait_gate.py`（纯函数，14 例）+ `tests/test_api/test_portrait_gaps.py`（接口，8 例）→ **28 passed** |
| 覆盖点 | 草稿可存 / 全缺 422（含"扫描件"文案）/ 单维缺 422 / gaps 结构 / 声明"暂时没有"不调模型 / 填内容只重评该维 / 其它维不变 / 审计记录 / 补齐后放行 |
| 迁移 | `c7e9a1b3d5f7 → d8f1b2c3e4a5` 成功 |
| 前端 | `pnpm build`（含 `vue-tsc -b` 类型检查）通过 |
| 后端全量 | **1784 passed / 128 skipped / 0 failed**（257s） |
| `ruff check app scripts tests` | **All checks passed** |

> 落地过程中顺带修的两处"测试靠闸门放水才通过"：
> `test_profile_snapshot` 与 `test_report_records.make_snap` 原来用**只有 basic 字段**的表单生成快照，
> 闸门一开就是 422 —— 已改成六维齐全的表单（这也更贴近真实链路：快照本来就该有六维）。

---

## 6. 遗留

1. **补充面板的样式**只用了现有 class，未做专门美化（功能优先）。
2. **多轮补充**已支持（`supplement_json.rounds`），前端暂只展示"当前缺什么"，不展示历史。
3. **重评提示词**目前复用 `function_key="resume_parse"` 的模型路由；若后续想单独给"补评"配模型，加一条路由键即可。
4. **存量空六维快照**按用户决定不迁移；它们匹配时走"缺维跳过/纯向量"兜底，不会报错。

---

## 7. 2026-10-27 补充：补充接口的降级与"声明冲突"（审计 J/K）

**J — LLM 故障不能吞用户输入。** 用户可能已经填了一大段经历/技能，如果 `rescore_dimensions`
抛异常就直接 500，这些内容会全部丢掉（前端只能重填）。现在的契约：

- 捕获异常 → **200 + `warning`**（"补充内容已保存，但评分服务暂时不可用，该维度仍然缺；请稍后重试"）；
- 用户填的内容**先写进 `supplement_json.rounds`**（含 `warning`），前端可原样回填重试；
- 该维仍是 missing，`complete=False`，快照闸门照旧拦住 —— 不会因为评分失败就放行一个假画像。

**K — 同一维"既填了内容又勾了暂时没有"。** 原先 `target = missing ∩ provided` 会重评该维，
而 `declared_absent` 又照写进表单 → 库里同时存在"有分"和"声明没有"，自相矛盾。现在：

- 本轮**被重评**的维度忽略其声明（内容优先），响应和审计记录都给出 `ignored_declared_absent`；
- 没填内容的缺维照常收声明（枚举回答仍是有效回答，快照放行）；
- `evaluate()` 的"有分优先于声明"的判定不变（它本来就容忍这种形态，K 只是不让脏数据进库）。

测试：`tests/test_api/test_portrait_gaps.py::test_supplement_degrades_when_llm_fails`、
`::test_declared_absent_ignored_for_rescored_dimension`、
`::test_declared_absent_still_works_for_untouched_dimensions`。

---

## 8. 2026-11-19 C 方案：补评改为"逐维 + 证据"

补评（`POST /resume/{id}/supplement`）在 C 方案里被接入统一的单维打分器
（`core/resume_agent/dimension_scoring.py`），对外行为不变、内部有两处关键变化：

1. **调用方式**：从"1 次调用评多维"改为"**每维 1 次**调用（并发 3、单维 45s）"。
   好处是单维失败隔离、提示词只带该维锚点；成本随补的维数线性增加（3 维≈3 次）。
2. **证据闭环**：补评先为每维造一条 `source="user_supplement"` 的证据
   （id 形如 `supp:<维>:<轮次>`，轮次自增），并入 `parsed_data.evidence_pool`，
   打分只能引用池内 id；`apply_rescores` 把 `evidence_refs/snippet/reason/status/model`
   一起写回。这样"有分必有证据"在补充面板这条路上也成立（此前补评分数没有证据，D 方案不可溯源）。

其他不变：`PUT /profile` 仍可存草稿；快照闸门仍只拦 `POST /profile/snapshot`；
「暂时没有」仍是枚举声明、不调模型（K 的忽略规则保持不变）。
