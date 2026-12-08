# 数据库 Schema 说明（`career_planning`）

> 来源：ORM 模型 `backend/app/domain/models/*.py` + DDL 脚本 `backend/scripts/apply_ddl.py` + alembic 迁移链。
> 说明：开发库由 `apply_ddl.py` 幂等建表/加列（迁移链主要作仓库一致性副本），下列为代码定义的终态 schema。

## 0. 环境与通用约定

- **数据库**：PostgreSQL，异步驱动 `asyncpg`；默认连接 `postgresql+asyncpg://postgres:postgres@localhost:5432/career_planning`。
- **扩展**：`vector`（pgvector），所有向量列固定 **`vector(1024)`**；向量索引用 **HNSW + `vector_cosine_ops`**。
- **常用类型**：`JSONB`（画像/原始行/统计/载荷）、`BIGSERIAL` 主键、`TIMESTAMPTZ` + `now()` 默认时间戳、`UUID`、`TSVECTOR`（STORED 生成列 + GIN 索引）。
- **时间戳**：业务表普遍含 `created_at`，多数含 `updated_at`（`onupdate=now()`）。
- **软关系**：`dimension_scores` 用 `(profile_type, profile_id)` 多态关联（学生/岗位共用一张分表），不设外键。

---

## 1. 用户与个人资料域

### `users` — 用户表（`models/user.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| username | VARCHAR(50) | NOT NULL，唯一 |
| password_hash | VARCHAR(255) | NOT NULL |
| email | VARCHAR(100) | 唯一，可空 |
| phone | VARCHAR(20) | 可空 |
| qq | VARCHAR(20) | 可空（DDL 补列） |
| wechat | VARCHAR(50) | 可空（DDL 补列） |
| role | VARCHAR(20) | 默认学生；白名单 student/admin（`core/roles.py`） |
| status | SMALLINT | 默认 1（启用） |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

> 历史列 real_name/age/gender/school/major/degree/grade/grad_year 已删除（见迁移 `d2e3…`）。

### `student_profiles` — 学生简历回填表单（`models/student_profile.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| user_id | BIGINT | PK，FK→`users.id` ON DELETE CASCADE |
| resume_form | JSONB | NOT NULL，简历回填完整表单（单一权威来源） |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

### `resumes` — 简历文件与解析结果（`models/resume.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| user_id | BIGINT | FK→`users.id`，NOT NULL |
| file_name | VARCHAR(255) | NOT NULL |
| file_path | VARCHAR(500) | NOT NULL |
| file_size | INTEGER | NOT NULL |
| content_hash | VARCHAR(64) | NOT NULL（去重） |
| page_count | INTEGER | 可空 |
| raw_text | TEXT | 抽取原文 |
| parsed_data | JSONB | NOT NULL，默认 `{}`，解析结构化结果 |
| supplement_json | JSONB | 缺维补充内容 |
| status | VARCHAR(20) | 默认 `uploaded` |
| error_message | TEXT | 失败原因 |
| version | INTEGER | 默认 1 |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

---

## 2. 画像快照与打分域

### `profile_snapshots` — 学生画像冻结快照（`models/profile_snapshot.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| user_id | BIGINT | FK→`users.id` CASCADE，索引 |
| profile_id | BIGINT | FK→`student_profiles.user_id` CASCADE |
| form_raw_json | JSONB | 快照时完整 resume_form |
| five_layers_json | JSONB | 五层画像（冻结） |
| six_dim_scores_json | JSONB | 六维分数（冻结，匹配读这份） |
| rubric_version | VARCHAR(20) | 量表版本 |
| embedding | vector(1024) | 画像向量（冻结） |
| serial_no | UUID | 默认 `uuid4`；与 user_id 组成唯一约束 |
| description | VARCHAR(255) | 默认 `''` |
| matched_at | TIMESTAMPTZ | 可空 |
| created_at | TIMESTAMPTZ | 默认 now() |

- 唯一约束：`(user_id, serial_no)`。

### `dimension_scores` — 维度分数（多态：学生 / 岗位共用，`models/dimension_score.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| profile_type | VARCHAR(20) | NOT NULL（学生/岗位类型） |
| profile_id | BIGINT | NOT NULL（多态关联，无 FK） |
| top_dimension | VARCHAR(50) | NOT NULL |
| sub_dimension | VARCHAR(50) | NOT NULL |
| score | FLOAT | NOT NULL |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

- 唯一约束：`(profile_type, profile_id, top_dimension, sub_dimension)`。

### `dimension_weights` — 各岗位类别维度权重（`models/dimension_weight.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| job_category | VARCHAR(50) | NOT NULL |
| top_dimension | VARCHAR(50) | NOT NULL |
| weight | FLOAT | NOT NULL |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

- 唯一约束：`(job_category, top_dimension)`。

### `report_records` — 职业发展报告记录（`models/report_record.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| user_id | BIGINT | FK→`users.id` CASCADE，索引 |
| profile_snapshot_id | BIGINT | FK→`profile_snapshots.id` CASCADE |
| serial_no | UUID | 默认 uuid4；与 user_id 唯一 |
| description | VARCHAR(255) | 默认 `''` |
| report_text | TEXT | 报告正文 |
| word_file_path | VARCHAR(512) | Word 导出路径 |
| created_at | TIMESTAMPTZ | 默认 now() |

### `snapshot_tasks` — 异步快照任务（`models/snapshot_task.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| task_id | VARCHAR(32) | PK |
| user_id | BIGINT | FK→`users.id` CASCADE，索引 |
| status | VARCHAR | 任务状态 |
| message | TEXT | 进度/错误信息 |
| snapshot_id | INTEGER | FK→`profile_snapshots.id` ON DELETE SET NULL |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

---

## 3. 岗位域（岗位角色 + 公司 + 多对多关联）

### `job_profiles` — 岗位画像（角色级，`models/job.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| title | VARCHAR(200) | NOT NULL |
| title_key | VARCHAR(200) | **STORED 生成列**：`lower(regexp_replace(btrim(title),'\s+',' ','g'))`，不可写 |
| industry | VARCHAR(100) | |
| level | VARCHAR(20) | NOT NULL，默认 `不限`（初/中/高/不限） |
| hard_skills | JSONB | 硬技能 |
| soft_skills | JSONB | 软技能 |
| salary_range | VARCHAR(50) | 主值薪资区间 |
| education_requirement | VARCHAR(50) | |
| experience_requirement | VARCHAR(100) | |
| career_path | JSONB | 晋升路径（确定性解析） |
| transition_paths | JSONB | 换岗方向（确定性解析） |
| certificates | JSONB | 所需证书 |
| requirement_intensity | JSONB | 岗位六维要求强度 |
| outlook | JSONB | 前景 |
| summary | TEXT | 摘要 |
| portrait_meta | JSONB | 画像元数据：rubric_version/status/importance_hint/error |
| source_data_ids | JSONB | 来源原始行 |
| source_url | TEXT | 招聘链接 |
| enrich_stats | JSONB | 链接富化统计 |
| salary_stats | JSONB | `{envelope, median, raw, n, sources}` |
| aggregate_card | JSONB | LLM 综合画像卡（含 excluded_noise/level_objections） |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

- 唯一索引：`uq_job_profiles_title_level (title_key, level)`（岗位名×等级各一条画像）。
- **无 company_id**：岗位↔公司是多对多，归属真相在 `job_company_links`。

### `job_raw_data` — 原始招聘行（导入前事实层，`models/job.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| title | VARCHAR(200) | NOT NULL |
| company | VARCHAR(200) | |
| city | VARCHAR(50) | |
| salary | VARCHAR(50) | |
| industry | VARCHAR(100) | |
| description | TEXT | |
| requirements | TEXT | |
| source | VARCHAR(50) | 来源渠道 |
| is_active | BOOLEAN | 默认 true |
| expire_at | TIMESTAMPTZ | 过期时间 |
| payload | JSONB | 原始行全量 + 抽取结果（聚合数据源 / 审计） |
| created_at | TIMESTAMPTZ | 默认 now() |

### `companies` — 公司（`models/company.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| name | VARCHAR(200) | NOT NULL，唯一 |
| industry | VARCHAR(100) | 索引 `ix_companies_industry` |
| scale | VARCHAR(50) | 规模 |
| region | VARCHAR(50) | 省（规范化名） |
| city | VARCHAR(50) | 市 |
| job_count | INTEGER | 默认 0 |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

### `job_company_links` — 岗位×公司多对多关联（`models/job_company_link.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| job_profile_id | BIGINT | FK→`job_profiles.id` CASCADE，NOT NULL |
| company_id | BIGINT | FK→`companies.id` CASCADE，NOT NULL；索引 |
| source | VARCHAR(20) | 默认 `import` |
| hit_count | INTEGER | 默认 1 |
| region | VARCHAR(50) | 招聘所在地（非公司总部） |
| city | VARCHAR(50) | |
| salary | VARCHAR(50) | 该次招聘薪资 |
| source_url | TEXT | 原始链接 |
| first_seen_at / last_seen_at | TIMESTAMPTZ | 首次/最近出现 |

- 唯一约束：`(job_profile_id, company_id)`。

---

## 4. 匹配与向量域

### `job_match_embeddings` — 岗位向量（`models/vector.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| job_profile_id | BIGINT | FK→`job_profiles.id`，NOT NULL |
| content | TEXT | 向量化文本 |
| embedding | vector(1024) | HNSW cosine 索引 `ix_job_match_embeddings_embedding` |
| metadata | JSONB | 映射名 `metadata_` |
| created_at | TIMESTAMPTZ | 默认 now() |

### `career_knowledge` — 职业知识库（RAG，`models/vector.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| title | VARCHAR(200) | NOT NULL |
| content | TEXT | NOT NULL |
| category | VARCHAR(50) | 分类 |
| embedding | vector(1024) | HNSW cosine 索引 `ix_career_knowledge_embedding` |
| metadata | JSONB | 映射名 `metadata_` |
| search_text | TEXT | jieba 分词后空格连接（应用侧写入） |
| tsv | TSVECTOR | **STORED 生成列**：`to_tsvector('simple', coalesce(search_text,''))`；GIN 索引 |
| created_at | TIMESTAMPTZ | 默认 now() |

### `job_match_records` — 匹配结果记录（`models/match_record.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| profile_snapshot_id | INTEGER | FK→`profile_snapshots.id` CASCADE，索引 |
| job_profile_id | BIGINT | FK→`job_profiles.id` CASCADE，索引 |
| rank | INTEGER | 默认 0 |
| score | FLOAT | 综合匹配分 |
| distance | FLOAT | 向量距离 |
| status | VARCHAR(20) | 默认 `success` |
| duration_ms | INTEGER | 耗时 |
| matched_at | TIMESTAMPTZ | 默认 now()，索引 |
| analysis | JSONB | 逐维缺口/依据 |
| rubric_version | VARCHAR(20) | 量表版本 |

---

## 5. 对话域（Chat）

### `chat_sessions` — 会话（`models/report.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | UUID | PK，`gen_random_uuid()` 默认 |
| user_id | BIGINT | FK→`users.id`，NOT NULL |
| title | VARCHAR(100) | |
| summary | TEXT | |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

### `chat_messages` — 消息（`models/report.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| session_id | UUID | FK→`chat_sessions.id`，NOT NULL |
| role | VARCHAR(20) | NOT NULL（user/assistant…） |
| content | TEXT | NOT NULL |
| tokens_used | INTEGER | 默认 0 |
| model_used | VARCHAR(50) | |
| viz | JSONB | 可视化载荷数组（雷达/柱/线/饼/表） |
| sources | JSONB | 引用溯源数组 |
| created_at | TIMESTAMPTZ | 默认 now() |

---

## 6. LLM 配置域（运行时热切换）

### `llm_providers` — 供应商（`models/llm_config.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| name | VARCHAR(100) | 唯一，NOT NULL |
| base_url | VARCHAR(500) | |
| api_key_encrypted | TEXT | Fernet 加密（`enc:v1:`），兼容历史明文 |
| enabled | BOOLEAN | 默认 true |
| sort_order | INTEGER | 默认 0 |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

### `llm_models` — 模型（`models/llm_config.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| provider_id | BIGINT | FK→`llm_providers.id` CASCADE，NOT NULL |
| model_name | VARCHAR(100) | NOT NULL |
| display_name | VARCHAR(100) | |
| kind | VARCHAR(20) | 默认 `chat`（chat/embedding） |
| dim | INTEGER | 向量维度 |
| temperature | FLOAT | |
| max_tokens | INTEGER | |
| enabled | BOOLEAN | 默认 true |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

- 唯一约束：`(provider_id, model_name)`。

### `llm_routes` — 功能键→模型路由（`models/llm_config.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| function_key | VARCHAR(50) | 唯一，NOT NULL（如 job_quality） |
| model_id | BIGINT | FK→`llm_models.id` CASCADE，NOT NULL；索引 |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

---

## 7. 采集、导入与调度域

### `data_import_jobs` — 导入批次（`models/import_job.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| file_name | VARCHAR(255) | NOT NULL |
| file_size | INTEGER | NOT NULL |
| status | VARCHAR(32) | 导入状态（含 `awaiting_confirmation` 切片暂停） |
| total_rows | INTEGER | 默认 0 |
| processed_rows | INTEGER | 默认 0 |
| success_count | INTEGER | 默认 0 |
| error_count | INTEGER | 默认 0 |
| errors | JSONB | 错误明细数组 |
| stats | JSONB | 聚合/富化/去重统计 |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

### `job_update_schedules` — 采集源调度（`models/scheduler.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| source_key | VARCHAR(200) | 唯一，NOT NULL（类型+标识哈希） |
| source_name | VARCHAR(200) | NOT NULL |
| source_type | VARCHAR(50) | 默认 `web` |
| source_url | TEXT | |
| industry | VARCHAR(100) | |
| keywords | VARCHAR(300) | |
| interval_days | FLOAT | 默认 7.0（当前自适应间隔） |
| min_interval_days | FLOAT | 默认 1.0 |
| max_interval_days | FLOAT | 默认 60.0 |
| last_run_at | TIMESTAMPTZ | |
| last_change_rate | FLOAT | 变更率 |
| last_item_count | INTEGER | 上次条数 |
| consecutive_no_change | INTEGER | 默认 0（连续无变化次数） |
| is_active | BOOLEAN | 默认 true |
| job_id | VARCHAR(100) | 采集任务标识 |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

### `industry_reports` — 行业报告（`models/scheduler.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| industry | VARCHAR(100) | NOT NULL |
| title | VARCHAR(300) | NOT NULL |
| content | TEXT | NOT NULL |
| sections | JSONB | 结构化章节 |
| source_urls | JSONB | 来源链接数组 |
| keywords | VARCHAR(300) | |
| item_count | INTEGER | 汇总条数 |
| is_ai_enriched | BOOLEAN | 默认 true |
| report_hash | VARCHAR(64) | 内容指纹（去重） |
| generated_at | TIMESTAMPTZ | 默认 now() |
| valid_until | TIMESTAMPTZ | 有效期 |
| created_at | TIMESTAMPTZ | 默认 now() |

---

## 8. 链接富化缓存域

### `link_fetch_cache` — 页面抓取缓存（`models/link_fetch_cache.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| url_hash | VARCHAR(64) | 唯一，NOT NULL |
| url | TEXT | NOT NULL |
| domain | VARCHAR(200) | 索引 |
| status_code | INTEGER | |
| content | TEXT | 页面正文/解析结果 |
| fetched_at | TIMESTAMPTZ | |
| expires_at | TIMESTAMPTZ | 过期时间；索引 |

### `link_xpath_templates` — 域名 XPath 模板仓库（`models/link_xpath_template.py`）
| 列 | 类型 | 约束 / 说明 |
|---|---|---|
| id | BIGINT PK | 自增 |
| domain | VARCHAR(200) | NOT NULL |
| field | VARCHAR(50) | NOT NULL |
| xpath | TEXT | NOT NULL |
| hit_count | INTEGER | 默认 0 |
| miss_count | INTEGER | 默认 0 |
| last_ok_at | TIMESTAMPTZ | |
| created_at / updated_at | TIMESTAMPTZ | 默认 now() |

- 唯一约束：`(domain, field)`。

---

## 9. 主要关系（文字 ER 图）

```
users ──1:N── resumes
users ──1:1── student_profiles
users ──1:N── profile_snapshots ──1:N── job_match_records ──N:1── job_profiles
users ──1:N── report_records ──N:1── profile_snapshots
users ──1:N── snapshot_tasks ──N:1── profile_snapshots(SET NULL)

job_profiles ──N:M── companies            （通过 job_company_links）
job_profiles ──1:1── job_match_embeddings

dimension_scores  多态关联：profile_type + profile_id（学生快照 / 岗位画像）
dimension_weights  按 job_category 提供维度权重

chat_sessions ──1:N── chat_messages

llm_providers ──1:N── llm_models ──1:N── llm_routes(function_key)

career_knowledge            知识库（向量 + 全文 GIN）
link_fetch_cache            按 url_hash 缓存
link_xpath_templates        按 (domain, field) 存 XPath
```

---

## 10. 历史遗留空壳表（ORM 已不映射，测试保留存在性）

下列早期表在初始迁移中建过，但当前 ORM 模型与业务代码已不再读写；`test_database.py` 断言其存在，故迁移链保留：

`ai_configs`、`ability_profiles`、`growth_paths`、`growth_plans`、`career_reports`、`job_matches`、`user_feedbacks`、`user_match_embeddings`。

> 对应提示词 `career_path.py` / `growth_plan.py` 也是 ORPHAN（无引用），与这些遗留表同源。
