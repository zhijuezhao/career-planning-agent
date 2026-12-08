# Step 12：六维量程切换（1–5 → 1–10）落地记录

> 日期：2026-10-25 / 26
> 设计稿：`docs/六维评分量表-十分制-设计稿.md`（v2，已按评审意见 R1–R15 修订）
> 结论：**已完成**。后端全量 `1752 passed / 128 skipped / 0 failed`，前端构建通过，`ruff` 通过。

---

## 1. 改了什么

### 1.1 评分标准（唯一真相）

| 文件 | 改动 |
|---|---|
| `app/core/dimensions/rubrics.py` | 六维 × 两侧 = 12 张 **10 条行为锚点**表；13 个子维各补三档锚点（低/达标/高）；`LEVEL_MEANING` 改 10 级；新增 `SCALE_MIN/SCALE_MAX/SCALE_STEP/ANCHOR_LEVELS/SCORING_RULES`；`render_rubric` 渲染量程 + 7 条打分手则 + 子维三档；`validate_rubrics` 校验 1–10 与子维锚点；`RUBRIC_VERSION = 2026-10-25.1` |

### 1.2 数据契约

| 文件 | 改动 |
|---|---|
| `app/core/resume_agent/schemas.py` | `SubDimensionScores.score` / `total_dim_score` 改 1.0–10.0 且**允许 None**（缺证据）；`_ensure_tenth()` 用 `round(x,1)` 校验步长（**不用** `x*10 % 1`，浮点坑，评审 R11）；新增"顶层=子维均值"一致性校验与"全空→total 为 None"派生 |
| `app/domain/models/job.py` | 新增 `job_profiles.portrait_meta` JSONB |
| `app/domain/models/profile_snapshot.py` | 新增 `profile_snapshots.rubric_version` |
| `app/domain/models/match_record.py` | 新增 `job_match_records.rubric_version` |
| `alembic/versions/c7e9a1b3d5f7_*.py` | 三列迁移（`b4d6f8a0c2e3 → c7e9a1b3d5f7`），全 nullable、可 downgrade |

### 1.3 提示词与岗位画像

| 文件 | 改动 |
|---|---|
| `app/core/llm/prompts/resume_parsing.py` | 量程 1–10 + 一位小数；**缺证据一律 null**；total 取非空均值；Schema 中的 `number(1-5)` 全部替换 |
| `app/core/llm/prompts/job_portrait.py` | 量程 1–10；单轴合成规则（主轴=最低可接受水平，重要性只做上下界）；`importance_hint`；示例值 3 → 5.5 |
| `app/core/job_agent/tools/portrait_builder.py` | 兜底默认值 3 → **5.5**；`_is_usable_dimensions` 接受 float（否则 6.5 会被判"不可用"）；`_split_importance` 把 `importance_hint` 摘出到 meta；产出 `portrait_meta = {rubric_version, status, importance_hint, portrait_error}` |
| `app/core/job_agent/field_groups.py` | `PORTRAIT_FIELDS` 加入 `portrait_meta` |

### 1.4 匹配

| 文件 | 改动 |
|---|---|
| `app/core/matching/job_matcher.py` | **缺维跳过**（`analysis.dimension_skipped`，不再按 0 分重罚）；六维全缺 → 降级纯向量 + `dimension_note`；新增 `ScaleMismatchError` + `_snapshot_rubric_version` / `_job_rubric_version`；严格模式拒绝量程混算；岗位有画像但无版本 → `scale_version_unknown` |
| `app/domain/services/matching_service.py` | 捕获 `ScaleMismatchError` → `MatchRunOutcome(scale_mismatch=True, message=...)`，**不落明细、不写 matched_at** |
| `app/api/v1/matching.py` | 拒绝时直接返回 0 结果 + 人话提示（提示重建画像） |
| `app/schemas/matching.py` | `dimension_score: float \| None`、`dimension_skipped`、`scale_mismatch`、`scale_version_unknown`、`dimension_note`；`MatchRunResponse.scale_mismatch/message` |
| `app/config.py` | 新增 `matching_strict_scale: bool = True`（`MATCHING_STRICT_SCALE`，默认开） |

### 1.5 落库口径

| 文件 | 改动 |
|---|---|
| `app/domain/services/snapshot_service.py` | 快照写 `rubric_version`（优先表单带回的版本，否则当前版本） |
| `app/domain/services/match_record_service.py` | 明细写 `rubric_version`（历史行保持 NULL，**不改写历史结论**） |
| `app/api/v1/resume.py` + `app/schemas/resume.py` | `/resume/upload` 返回 `rubric_version` |

### 1.6 前端

| 文件 | 改动 |
|---|---|
| `api/profile.ts` | `UploadParseResult.rubric_version`；`SubDimensionScores.score: number \| null`；`DimensionScoring.dimensions` 允许 null |
| `views/guide/GuideParseView.vue` | 雷达 `max: 5 → 10`；扁平六维**跳过 null**（不写 0）；`resumeForm` 带回 `rubric_version` |
| `views/business/ResumeView.vue` | 雷达 `max: 5 → 10` |
| `components/DimensionBar.vue` | 默认量程 `5 → 10`（配色按比例，自动适配） |
| `app/core/chat/viz.py` | `RADAR_MAX = 10` |

### 1.7 脚本

| 文件 | 用途 |
|---|---|
| `scripts/migrate_dimension_scale.py` | 干跑 / `--apply` / `--restore`；先分 `fallback`（转 NULL）与 `healthy`（`2*old-0.5`）；幂等（按 `portrait_meta.rubric_version` 跳过）、写前备份 |
| `scripts/calibrate_rubric.py` | **只读**校准：双跑稳定性、区分度观察、可选 Spearman、单调性三档 |

---

## 2. 存量迁移结果（本次实际执行）

| 项 | 数值 |
|---|---|
| 岗位画像总量 | 267 条 |
| 识别为兜底默认值 | **12 条 → `requirement_intensity` 置 NULL**（`portrait_meta.status="fallback"`） |
| 正常迁移（`2*old-0.5`） | **75 条** |
| 无画像/形状不合法（不动） | 180 条 |
| 兜底占比 | 4.5%（< 20% 阈值 → 按设计直接迁移，**不重跑** 231 个画像） |
| 幂等验证 | 第二次 `--apply`：`changed=0, skipped=279` ✅ |
| 备份 | `backend/scripts/_backup/dimscale_20261026_000959.json` |
| 回滚 | `python -m scripts.migrate_dimension_scale --restore <备份>` |

> 旧 3 分 → 新 **5.5** 分：这是"两锚点中点"，语义是"旧数据只有 5 档粒度、无法区分 5 与 6"，
> 比强行取整更诚实（评审 R2 的争议点已在设计稿 §11 说明）。

---

## 3. 验收

| 项 | 结果 |
|---|---|
| 后端全量测试 | **1752 passed / 128 skipped / 0 failed**（321s） |
| `ruff check app scripts tests` | **All checks passed** |
| 前端学生端构建 | `pnpm run build` **✓ built in 6.5s** |
| Alembic | `upgrade head` 成功；三列 nullable、可 downgrade |
| 迁移幂等 | 二次执行 0 变更 |
| 新增契约测试 | `TestTenPointScale`（7 例：步长 5.55 拒 / 6.3 浮点坑 / null 合法 / 顶层≠子维均值拒 / total 派生 / 全空 total=None）；`test_renders_scale_and_scoring_rules`（量程+7 条手则真的进了提示词） |

### 3.1 顺带修掉的历史问题

- `compute_match_score` 里 **"岗位无要求 = 满匹配"导致缺维假满分**（原记录 §5.2 遗留项 2）：
  现在缺维**跳过**并在 `dimension_skipped` 写明原因，六维全缺才降级纯向量。
- 测试夹具快照补 `rubric_version`（否则严格模式会把"夹具快照 vs 已迁移岗位画像"判成量程不一致，
  曾让 `relaxed_distance` 兜底用例假失败）。

---

## 4. 行为变化（用户可感知）

1. 六维分数从 1–5 整数变为 1–10、一位小数；雷达量程 10。
2. 简历里**没有证据**的维度不再给 1 分，而是空（`null`）——后续"缺失维度补充面板"（Step 13）就基于它。
3. 旧快照（`rubric_version IS NULL`）在严格模式下**会被拒绝匹配**并提示重建画像（`MATCHING_STRICT_SCALE=true` 默认）。
   想临时放开：`MATCHING_STRICT_SCALE=false`（只标注不拦）。
4. 历史匹配明细的分数**不改写**，新行带 `rubric_version`；旧行在库内是 NULL（旧 1–5 口径）。

---

## 5. 遗留 / 下一步

1. **Step 13（原批次 A 的缺维闸门）**：`portrait-gaps` 接口 + 解析页分步补充面板 + 快照 422 闸门
   —— 依赖本步的 `null` 语义与"缺维跳过"。
2. **校准脚本尚未跑真实样本**：需要你提供 ≥10 份脱敏简历文本（`scripts/calibrate_rubric.py`）。
3. **岗位画像重跑**：本次兜底占比 4.5% 未触发重跑；若后续想看更细的区分度，可对 87 条已迁移画像重跑一遍。
4. **后端镜像**：dev 栈是 bind mount + `--reload`，代码已生效；生产镜像需重新构建才会带上新量表。
