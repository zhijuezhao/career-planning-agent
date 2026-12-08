# 交接：岗位数据导入链路改造 B1–B5（2026-10-04）

> 给**新对话**用。本文自包含：目标、已冻结的决策、改了什么、怎么验、还剩什么。
> 若你（新会话）只读一份文件，就读这份。

---

## 0. 一句话状态

**B1–B5 五批全部实现完毕、单元测试与真实文件回归全部通过、目标已标记 complete。**
代码**全部未 commit**。只剩两件事：① 启动 Docker 后跑一次 DB 全链路验收（脚本已写好）；
② 定一个技能权重口径（一行配置）。

---

## 1. 背景与目标

项目：`D:\code\Qoder\student job agent`（大学生职业规划智能体，FastAPI + Postgres/pgvector + Vue 管理端）。

用户要导入一份真实表格 **《原始比赛数据_清洗后.xlsx》（524 行 × 12 列，智联招聘数据）** 做
**第一波岗位画像构建**。原实现把 524 行导入成了**只有 1 条记录**，用户要求查因并修复。

已定位的**三个真实事故**（改造的动机，务必保留）：

| 事故 | 现象 | 根因 |
|---|---|---|
| A | 524 行 → 1 条 | ① `IMPORT_MAX_ROWS=100` 只读前 100 行；② 那 100 行恰好全是 `C/C++`；③ 去重键 `(岗位名, 公司)` 且**无公司列** → 100 行共用一个键，删 99 留 1 |
| B | 4366 行 → 1 条 | 同上：`岗位名称` 只有 9 个**类别值** + 无公司列 + 无唯一标识 |
| C | 1480/1481 导入 0 条却报成功 | xlsx 导出损坏：真实数据表未被 workbook 引用，代码读到空壳表；**空读被当成功** |

另有两个隐藏缺陷：**7 个非空列未映射**（薪资/岗位详情/地址/岗位来源地址/公司类型/公司详情/更新日期 → 薪资清洗整段跳过、`<br>` 不清洗、城市被填成"未知"）；**薪资 `X-Y万` 被当年薪 ÷12**（`1.2-1.3万` → `1000-1083`，错 12 倍），且质检模型会据此判"薪资矛盾"把 B 级压成 C 级。

---

## 2. 用户已冻结的决策（**不要重新讨论，照做**）

### 2.1 映射（B1）
- 「做好映射，不一定要字段完全匹配，比如"薪资"和"公司薪资"这种，只要关键字段是匹配的就好」
  → 实现成**三层匹配**：精确 → 包含（最长别名优先，同长取靠后）→ 未命中原样保留。

### 2.2 岗位编码（B2）
- 「岗位编码可以做，做为岗位的标识字段也可，根据实际需要进行判断是否需要」
  → 判定**需要**：487 个唯一值，与 `岗位来源地址` 严格 1:1 → 作**去重主键**首选。
- 另：URL 必须**去掉查询串**（`preactionid` 是导出会话 id，下次导出必变）。

### 2.3 薪资（B1）
- 「默认薪资都是月薪，不用除以12」→ 裸 `X-Y万` 按**月薪 ×10000**。
- 「主值 ×N/12 + 保留原文」→ `元·N薪` 按 N/12 折算，**原始文本另存** `salary_raw`。
- 「保留（仅 /年、年薪 才 ÷12）」→ 显式年化分支保留（本表 0 行受影响）。
- 「salary_range 两者都存」→ 薪资主值取**区间包络**，**中位数区间 + 原文 + 条数**进 `salary_stats`。

### 2.4 切片与暂停闸门（B3）
- 原话：「这个文档有 500 多行，一次无法处理，就做好切分机制，将该文档切成好几份进行传输，
  序列号按 1、2、3、4 后缀等等依次标识……每一个传输完成后就暂停，等待人工确认后，
  再进行下一个切片的处理，这样就可以保持数据的完整性不被丢失，还能兼顾性能与安全」
- 「合适，用新增的 `awaiting_confirmation`」→ 状态名就是 `awaiting_confirmation`（21 字符，
  故 `data_import_jobs.status` 列宽从 `VARCHAR(20)` 加宽到 **32**）。

### 2.5 聚合顺序（B4）—— **顺序 B，不是顺序 A**
- 用户原话：「方案我想是通过大模型判断，进行综合性评估，从而取其精华去其糟粕，合成完整的岗位画像」
  以及「为什么要六维取值，不能将聚合后的画像进行六维评分吗」
- 结论：**先 LLM 把一组招聘综合成一张「岗位综合画像卡」→ 再对这张卡评一次六维**。
  不做"逐条评分再取均值"（序数均值不严谨、信息不足的行会趋中、且成本是 N 倍）。
- 综合卡**必须落库**（`job_profiles.aggregate_card`）且必须含 `excluded_noise`
  （模型显式说出丢了什么）与 `level_objections`（对等级初判的异议）——否则无法复核。
- 另要求：**只重跑聚合**的脚本（不重烧抽取的 LLM 额度）。

### 2.6 等级划分（B4）—— **顺序 S2 + 规则 C**
- 「要先做好综合的岗位信息，然后按照规则进行划分，划分出初中高级岗位，具体的划分细则与我讨论」
  → 讨论后定 **S2**：规则**先给每条初判等级（带依据）** → 按 `(岗位名, 等级)` 分组综合 →
  规则**终裁**（不足 3 条并入「不限」）。选 S2 是因为"先综合再划分"会把等级差异抹平。
- 定级规则 **C**：绝对阈值 `<6000 初级 / 6000–12000 中级 / ≥12000 高级`；
  **但**该岗位薪资跨度 **≥5×** 时改用**该岗位自己的 p33/p66**（否则 `日语翻译 4000-9000`
  与 `Java 4000-37500` 用同一把尺子不公平）。
- 最小样本量 **≥3**；**面议**：有文本依据按依据，无依据 → **「不限」（不自己编）**。
- 「岗位名不补全，但要标注初级、中级、高级来进行区分，内容也要做区分」
  → `C/C++` 保持 `C/C++`；靠 `level` 区分。

### 2.7 技能（B5）
- 「要 key_skills 参与人岗匹配」+ 选 **A+B**：A 把 `key_skills` 拼进**岗位向量**（负责召回）；
  B 单独算**显式命中率**（负责可解释，学生端能看到"差在哪几项"）。
- 归一化：「技能只提取最重要的部分，如 java开发，java，只要 java」
  → **仅形态归约** + 数量上限 **核心 ≤20 / 加分 ≤10**。
- 「等级适配信号本轮先不纳入」。

### 2.8 DDL（B4）
- 「同意」`level` 非空默认「不限」+ 唯一键改 `(title_key, level)`；
- 「新增 JSONB 列」`salary_stats`；另加 `aggregate_card`、`job_raw_data.payload`。

---

## 3. 改了什么（文件清单）

### 3.1 新增生产代码（11）
```
backend/app/core/skills.py                                  技能归一化（受控词表 + 最长匹配 + 词边界）
backend/app/core/job_agent/levels.py                        等级划分（规则 C + 文本依据 + ≥3 终裁 + normalise_level）
backend/app/core/job_agent/slices.py                        切片 + manifest + 三层完整性校验（纯数据层）
backend/app/core/job_agent/aggregate.py                     聚合纯数据层（分组/组输入/薪资统计/卡片校验/display_title/build_payload）
backend/app/core/llm/prompts/job_aggregate.py               综合卡提示词（不许编 / 显式说丢了什么 / 键名钉死）
backend/app/core/job_agent/tools/job_aggregator.py          job_aggregator 工具（失败不静默 + 重试）
backend/app/domain/services/job_aggregate_service.py        阶段 8 编排（读 job_raw_data → 分组 → 综合 → 六维 → upsert）
backend/scripts/rerun_aggregate.py                          只重跑聚合（--title / --dry-run）
backend/scripts/acceptance_import_pipeline.py               **DB 全链路验收脚本（一条命令，待你启动 Docker 后跑）**
backend/alembic/versions/d1f2a3b4c5e6_widen_import_job_status.py    status VARCHAR(20)→32
backend/alembic/versions/e2a4c6d8f0b1_level_aware_profile_uniqueness.py  5 项 DDL
```

### 3.2 修改生产代码（18）
```
backend/app/core/job_agent/tools/data_loader.py      三层列映射 resolve_column() + 17 个新别名 + column_match 轨迹 + 未识别列告警 + read_raw_table()
backend/app/core/job_agent/tools/pre_cleaner.py      _split_address()（`常德-None`→`常德`）+ 薪资规则重写（13 条正则→可审计规则）+ salary_raw 保留
backend/app/core/job_agent/tools/dedup.py            标识优先去重（code→source_url→(名,公司)→行哈希）+ 50% 删除护栏 + _removal_alerts
backend/app/core/dedup_keys.py                       normalise_source_url()（去查询串，preactionid 会变）
backend/app/core/job_agent/graphs/import_pipeline.py node_dedup 返回 dedup_stats（并在 JobImportState 声明）
backend/app/api/v1/admin/import_module.py            上传即切片 + _slice_dir/_build_slices + /process 成为"继续下一片"放行口 + 进度/SSE 暴露切片号 + 空表 400
backend/app/api/v1/admin/_import_runner.py           _resolve_slice / _finish_slice（累计计数、停在 awaiting_confirmation）/ _touched_titles / _run_aggregation
backend/app/api/v1/admin/jobs.py                     _assert_title_free → _assert_profile_key_free（按 (title,level)）+ 新建/编辑收敛 level
backend/app/domain/models/job.py                     level NOT NULL 默认「不限」+ salary_stats + aggregate_card + JobRawData.payload
backend/app/domain/models/import_job.py              状态常量 + IMPORT_PROCESSABLE_STATUSES/TERMINAL + status String(32)
backend/app/domain/services/company_service.py       province_of_city()（城市→省份反查）
backend/app/domain/services/job_persist_service.py   _find_profile(title_key, level) + 写 salary_stats/aggregate_card + write_raw_job 落 payload
backend/app/schemas/admin.py                         ImportProgressResponse 增加 slice_total/done/next/state/warning
backend/app/config.py                                import_slice_size=50 / import_aggregate_enabled=True / matching_skill_weight=0.15
backend/scripts/apply_ddl.py                         新增 AlterSpec + _alter()（COLUMN_SPECS 会跳过已存在列，ALTER 必须单独一类）+ 3 新列 + level 三步 + 唯一索引替换
backend/app/core/matching/job_matcher.py             extract_key_skills() + build_job_text 纳入 key_skills/加分技能（两侧归一化）+ compute_match_score 增 skill_overlap/skill_weight + _candidate_skills()
backend/app/core/resume_agent/embedding_text.py      学生技能过 normalise_skills()（与岗位侧同口径）
frontend/admin/src/views/Import.vue                  状态"待确认（有下一片）"+「继续下一片」按钮 + 「第 k/N 片」+ 空表警示
```

### 3.3 测试
新增 9 个：`test_import_slices.py`、`test_import_slice_gate.py`、`test_import_runner_dedup_alert.py`、
`test_job_levels.py`、`test_job_aggregate.py`、`test_job_aggregate_service.py`、`test_skills.py`、
`test_dedup_keys.py`、`test_company_service_geo.py`

修改 7 个：`test_job_agent_pre_cleaner.py`、`test_job_agent_data_loader.py`、`test_job_matcher.py`、
`test_embedding.py`、`test_company_service.py`、`test_admin_import.py`、`test_admin_jobs.py`

---

## 4. 关键不变量（新会话**不要破坏**）

1. **`title_key` 生成列表达式三处必须逐字一致**：`core/dedup_keys.TITLE_KEY_SQL`、
   `core/dedup_keys.normalise_title`、`scripts/apply_ddl.py` 的 DDL。
2. **`job_profiles.level` 必须 NOT NULL**：唯一索引是 `(title_key, level)`，而 PG 唯一索引里
   **NULL 互不相等** → 可空等于挡不住重复。**任何**创建 `JobProfile` 的地方都必须给 level
   （`normalise_level()` 收敛；ORM 有 default，但 `**model_dump()` 会显式传 None → 插 NULL）。
3. **旧唯一索引 `uq_job_profiles_title_key` 必须已删**（在 `DROP_INDEX_SPECS` 里），
   否则"同名不同等级"的第二条画像会被顶回去。
4. **`job_raw_data.payload` 是聚合阶段唯一的数据来源**：`hard_skills`/`soft_skills`/
   `education_requirement`/`experience_requirement`/`code`/`district`/`company_type`/
   `company_detail`/`updated_date`/`salary_raw` 在 raw 表上**没有列**，只在 payload 里。
5. **裸 `X-Y万` 按月薪**（不 ÷12）；只有显式 `/年`、`年薪` 才 ÷12。
6. **切片模式下 `nrows=None`**：片大小本身就是成本闸门；再套 `IMPORT_MAX_ROWS` 会把尾片二次截断。
7. **聚合只在最后一片之后跑**（一个岗位组会跨片）；聚合失败**不改**已 `completed` 的导入状态，
   只往 `job.errors` 追加一条可读告警（原始数据确实已完整入库）。
8. **`awaiting_confirmation` 时 `/process` 必须放行**（它同时是"继续下一片"），
   且**续跑不重置计数**（只在第一片重置）。

---

## 5. 怎么验证

### 5.1 本机可跑（无需 DB）
```powershell
cd backend
python -m pytest tests/test_core/test_import_slices.py tests/test_api/test_import_slice_gate.py `
  tests/test_api/test_import_runner_dedup_alert.py tests/test_core/test_job_levels.py `
  tests/test_core/test_job_aggregate.py tests/test_core/test_job_aggregate_service.py `
  tests/test_core/test_skills.py tests/test_core/test_job_agent_dedup.py `
  tests/test_core/test_dedup_keys.py tests/test_core/test_job_agent_pre_cleaner.py `
  tests/test_core/test_job_agent_data_loader.py tests/test_core/test_company_service_geo.py `
  tests/test_core/test_job_agent_import_pipeline.py tests/test_core/test_job_agent_schema_detect.py `
  tests/test_core/test_job_matcher.py tests/test_core/test_embedding.py `
  tests/test_core/test_link_enrich_urls.py tests/test_core/test_job_agent_prompts.py `
  -q -p no:cacheprovider
# 最近一次：337 passed
```
```powershell
python -m ruff check app scripts   # 改动文件全绿；全仓 3 个 W292 在**旧的** alembic 文件里
cd frontend/admin ; npx vue-tsc --noEmit -p tsconfig.json   # exit 0
```

### 5.2 DB 全链路（**需要你启动 Docker Desktop**）
```powershell
docker compose up -d
docker exec -e PYTHONPATH=/app/backend -e PYTHONIOENCODING=utf-8 -w /app/backend `
  career_backend python scripts/acceptance_import_pipeline.py
# 真实 524 行全量（≈25 分钟 / ≈660 次 LLM）：
  ... python scripts/acceptance_import_pipeline.py --full
#    --full 需要真实文件在 /data/原始比赛数据_清洗后.xlsx 或 /app/backend/uploads/import/ 下
```
验收脚本覆盖：切片清单三层校验、`awaiting_confirmation` 闸门与"继续下一片"、进度只增不减、
`(岗位名,等级)` 唯一键、`payload`/`salary_stats`/`aggregate_card` 落库、六维齐全、
技能已归一化且 ≤20、城市纯化、薪资月薪量级、B2 编码不重复行不丢、**聚合幂等**，并自清理。

### 5.3 真实文件回归报告（已产出，可直接读）
```
.dsh-tmp/b1_regression.md            列映射 12/12、city_fixed 524→0、薪资换算前后对比
.dsh-tmp/b1_mapping_verify.md        分层映射（真实 12 列 + 18 个合成改名列）
.dsh-tmp/b2_regression.md            三份真实文件去重前后 + 护栏触发
.dsh-tmp/b3_slices_regression.md     524 行切 11 片、校验 0 问题、篡改/丢片检测
.dsh-tmp/b4a_levels_regression.md    规则 C vs A、分组数 104→87、逐条依据、不限组构成
.dsh-tmp/b4c_live_aggregate.md       **真实 LLM 活体**综合卡（含 excluded_noise/differentiators）
.dsh-tmp/b5_skills_regression.md     技能归约、词表覆盖、上限、向量文本、命中率
```

---

## 6. 关键实测数字（回归基线，改动后应保持一致）

| 指标 | 值 |
|---|---|
| 真实表 | 524 行 × 12 列；`岗位名称` 唯一值 **49**；`岗位编码` 与 `岗位来源地址` 各 **487** 唯一（严格 1:1） |
| B1 | 列命中 12/12；`city_fixed` 524→**0**；`salary_normalised` 0→**498**；`html_tags_removed` 0→**431**；`district_extracted` 507 |
| B2 | 524→**487**；4366 行文件→**3794**；354 行文件→**313** |
| B3 | 524 行切 **11 片**（10×50+24）；校验 0 问题 |
| B4 | 初判 104 组 → 终裁 **87 组**；等级分布 初 206/中 131/高 75/不限 75 |
| 成本 | 抽取 487 + 综合 87 + 六维 87 ≈ **661 次 LLM**（原先 1948），约 25 分钟 |

---

## 7. 还剩什么

### ① 技能权重口径（**需要用户一句话**）
现状（`config.matching_skill_weight = 0.15`）是**混合**：`base×(1−w) + 命中率×w`。
实测副作用：总分**整体略降**（命中率通常低于 base）。

| 场景 | 总分 |
|---|---|
| 不计技能 | 0.900 |
| 命中率 0.75 | 0.878 |
| 命中率 0 | 0.765 |

- 保持现状 = 技能真正参与区分（排序更看重技能）；
- 若用户要"技能只加分不扣分"→ 改成 `base + w×命中率`（封顶 1.0）。
- **改一处 `compute_match_score` 的混合公式即可**（`app/core/matching/job_matcher.py`）。

### ② DB 全链路验收（**被外部条件卡住**）
本机：Docker Desktop **未运行**、无原生 Postgres、无 `psql`、5432/8000 均关闭，
且本会话**审批已禁用**（不能再请求扩权）。脚本已就绪，见 §5.2。

### ③ 可选的后续（用户尚未要求）
- 词表补全：`.dsh-tmp/b5_skills_regression.md` 里列了 19 个未进词表的真实技能
  （多为软技能/领域词，如 预算管理/风险管控/高分子/材料 —— 它们**原样保留**是**预期行为**）。
- 等级适配信号（学生 level vs 岗位 level 降权）——用户明确**本轮不纳入**，留作后续。
- 老数据的 `salary_stats`/`aggregate_card`/`payload` 补跑：`scripts/rerun_aggregate.py`
  （注意：raw 表的 payload 只能靠**重新导入**补齐，老数据没有）。

---

## 8. 环境坑（新会话一定会踩）

1. **`backend/.env` 存在，仓库根也有 `.env`**：`Settings` 从 **CWD** 读 `.env`，
   而**仓库根**的 `.env` 含 `POSTGRES_*` 等 `Settings` 未定义的键 → `extra_forbidden` 校验失败。
   → 在仓库根跑脚本会炸；**在 `backend/` 下跑**，或在没有 `.env` 的 CWD 跑（脚本内自行注入所需键）。
2. **`backend/.env` 里 `LLM_DEFAULT_MODEL=longcat`**（仓库根是 deepseek）。
   本会话的活体验证用的是 **deepseek**（从仓库根 `.env` 注入）；上生产请注意路由绑定。
3. **pytest 的 `tmp_path` 在本机被拦**（沙箱把 `%TEMP%` 判为工作区外 → `PermissionError WinError 5`）。
   → 需要落盘的测试请自建 fixture 在**工作区内**建目录（见 `tests/test_core/test_import_slices.py`
   的 `work_dir` fixture）；不需要落盘的测试不受影响。
4. **无 DB 时 DB 用例是 `error` 而不是 `failed`**（连接被拒），全量跑 pytest 会因逐条等待超时
   **超过 10 分钟**；按 §5.1 的文件清单跑即可。
5. **`StructuredTool` 是 pydantic 模型**，`monkeypatch.setattr(tool, "ainvoke", ...)` 会抛
   `ValueError: no field "ainvoke"` → 请替换**模块级名字**（见 `test_job_aggregate_service.py` 的 `_StubTool`）。
6. **`apply_ddl.py` 的 `COLUMN_SPECS` 只在列不存在时执行**；`ALTER COLUMN`（加宽/置非空）
   必须放 `ALTER_SPECS`（走 `_alter()`），否则会被静默跳过。

---

## 9. 建议的接手顺序

1. `git status` / `git diff --stat` 看改动面（**全部未 commit**）。
2. 按 §5.1 跑测试 + ruff + `vue-tsc`，确认基线。
3. 问用户 §7① 那个技能权重口径 → 若要改，改 `compute_match_score` 的混合公式 + 加一条测试。
4. 用户启动 Docker Desktop 后，按 §5.2 跑验收脚本（先默认小样本，通过再 `--full`）。
5. 验收通过后再决定是否 commit（建议按 B1–B5 分 5 个 commit，消息里带上本文件的路径）。
