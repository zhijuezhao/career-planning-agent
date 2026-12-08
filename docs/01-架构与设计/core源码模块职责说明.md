# `backend/app/core` 源码模块职责说明

> 范围：`backend/app/core/` 下全部 Python 源码（已排除 `__pycache__`），共 116 个 `.py`。
> 定位：`core` 是后端的**领域核心层**——不包含 HTTP 路由（在 `api/`）、ORM 模型（在 `domain/models/`）、数据库会话（在 `infrastructure/`），只放可复用的业务逻辑、算法、Agent 图、提示词与公共工具。
> 阅读顺序建议：先看「顶层包地图」和「两条主数据流」，再按职能分组深入。

---

## 一、顶层包地图（按职能域）

| 职能域 | 路径 | 一句话职责 |
|---|---|---|
| 根目录公共工具 | `core/*.py` | 跨模块复用的纯函数：去重键、技能归一化、行政区划、角色白名单、限流、日志脱敏 |
| 评分标准公共层 | `core/dimensions/` | 六维评分量表的唯一真相（学生侧 / 岗位侧两套标准，同名同量程） |
| LLM 接入层 | `core/llm/` | 多模型网关、Provider 适配、运行时注册表、密钥加密、向量模型、用量计量、全部提示词 |
| 知识库检索 RAG | `core/rag/` | 职业知识库的入库索引、混合检索（向量 + 关键词）、中文分词文本构造 |
| 内容安全 | `core/safety/` | 输入/输出合规过滤（歧视、虚假承诺）+ 免责声明追加 |
| 对话智能体 Agent | `core/agent/` | ReAct 图、节点、策略可插拔、Agent 可调用的一组工具 |
| 对话非 Agent 链路 | `core/chat/` | L1 意图路由、确定型工作流、可视化/溯源载荷、流式重试边界 |
| 简历画像流水线 | `core/resume_agent/` | 简历解析 → 五层画像 → 六维打分 → 向量 → 报告 的 LangGraph 流水线 |
| 岗位采集导入流水线 | `core/job_agent/` | 原始表格/网页 → 清洗去重 → 聚合画像 → 入库 的流水线、定时调度与纯数据工具 |
| 链接富化 | `core/link_enrich/` | 表格内 URL 发现 → SSRF 守卫 → 抓取 → 结构化提取 → 确定性合并 |
| 人岗匹配 | `core/matching/` | 学生快照与岗位的向量召回 + 六维加权 + 技能重叠 + 兜底匹配 |
| 空占位包 | `core/abilities/` | 仅空 `__init__.py`，预留能力域，当前无实现 |

### 两条主数据流（理解全仓的骨架）

**A. 学生侧（简历进来 → 画像与匹配）**
```
resume_agent/graph.py 流水线
  pdf_text_extractor → resume_parser(LLM) → five_layer_mapper
  → score_deriver(写六维分) → profile_embedder(1024向量)
  → report_builder(报告) → persist 入库
        │
        └─→ matching/job_matcher：拿快照分数/向量/技能 对比岗位 → 出匹配度与雷达缺口
```

**B. 岗位侧（外部数据进来 → 岗位画像入库）**
```
job_agent/graphs/import_pipeline.py
  data_loader → pre_cleaner → dedup → link_enrich 富化 → quality_judge(LLM 评级)
  → job_extractor(LLM 抽字段) → portrait_builder/aggregator(LLM 六维画像) → db_writer 入库
另有 crawl_pipeline：web_collector → url_fetcher → report_summarizer 出行业报告
scheduler：按来源变更率自适应调度上述采集
```

---

## 二、根目录公共工具（`core/` 直接下级）

| 文件 | 职责 | 关键入口 / 符号 |
|---|---|---|
| `__init__.py` | 空包标记，不导出内容 | — |
| `dedup_keys.py` | 岗位去重键，分两层：落库唯一键 = 归一化岗位名 + 等级；文件内去重 = (岗位名, 公司名)；另做 URL 归一化 | `normalise_title` / `normalise_company_name` / `job_dedup_key` / `normalise_source_url` |
| `skills.py` | 技能词归一化（受控词表 + 最长匹配，只做形态归约不机械剥后缀）；核心技能 ≤20、加分 ≤10；技能重叠度计算 | `normalise_skill` / `normalise_skills` / `unmapped_skills` / `match_skill_overlap` |
| `geo_divisions.py` | 全国省→市两级行政区划参考数据（脚本生成，勿手改）；提供短名推导与地名归一化 | `_shorten`；数据字典 |
| `roles.py` | 用户角色白名单唯一来源（当前 `student` / `admin`）；既是类型校验也是运行时元组，新增角色只改这里 | `UserRole`(Literal) / `USER_ROLES` / `is_valid_role` |
| `rate_limit.py` | 进程内滑动窗口限流，专给简历上传重接口用；失败也计数；多 worker 时为每进程上限 | `SlidingWindowLimiter` / `resume_upload_limiter` / `check_resume_upload` |
| `log_privacy.py` | 日志脱敏：姓名/电话/学校/公司等不进原文，改用长度 + sha256 前 12 位指纹对齐同一次输出 | `text_fingerprint` / `log_safe_summary` |

---

## 三、评分标准公共层 `core/dimensions/`

> 学生侧与岗位侧共用同一套六维**名称**，但评分**标准分侧**（一侧评能力水平、一侧评要求强度，方向相反，不可互推）；1–10 分制、步长 0.1。

| 文件 | 职责 |
|---|---|
| `__init__.py` | 对外导出量表常量与渲染函数 |
| `rubrics.py` | 六维评分量表唯一真相：维度顺序、两侧锚点文本、量程常量；`validate_rubrics` 自检一致性；`render_rubric` 把对应侧标准拼进提示词；`side_label` 侧别标签 |

---

## 四、LLM 接入层 `core/llm/`

### 4.1 模型调用与配置（非提示词）

| 文件 | 职责 | 关键入口 |
|---|---|---|
| `__init__.py` | 网关 / 向量模型的公开 API 导出 | — |
| `gateway.py` | LLM 网关：多模型热切换 + Adapter 隔离 + 多 Provider fallback；上层只认 `get_llm_gateway()`，按 `function_key` 路由到 DB 绑定模型，未绑定回落默认；配置改完不重启即生效 | `LLMGateway` / `get_llm_gateway` / `clear_gateway_cache` / 三个异常类 |
| `models.py` | Provider 配置模型与 Adapter 工厂；**全仓唯一直接接触 `langchain-openai` SDK 的边界**，换供应商/SDK 只改这里 | `LLMProviderConfig` / `build_provider_configs` / `create_chat_model` |
| `registry.py` | 功能键 → 模型的运行时注册表：DB 三表重载成内存快照，热路径不碰库；保存配置后清缓存即生效；DB 为空时回退 env | `RegistrySnapshot` / `RouteSpec` / `load_snapshot` / `reload_registry` / `resolve_route` / `invalidate_llm_registry` |
| `secrets.py` | API Key 加密存储与掩码回显；`enc:v1:` Fernet 加密，兼容历史明文，对外只回掩码；加密密钥与 JWT 密钥解耦 | `encrypt_secret` / `decrypt_secret` / `mask_secret` / `is_encrypted` / `needs_reencrypt` |
| `embeddings.py` | 向量模型封装；DB 向量列固定 1024 维，维度不符提前抛错避免 pgvector 写入时报难懂的错；带缓存 | `DimCheckedEmbeddings` / `get_embeddings` / `ensure_vector_dim` / `clear_embeddings_cache` / `EmbeddingDimError` |
| `usage.py` | 用量计量：从 LangChain `AIMessage.usage_metadata` 取 prompt/completion/total token，缺字段时告警不崩 | `TokenUsage` / `extract_usage` / `usage_or_warn` |

### 4.2 提示词 `core/llm/prompts/`

> 每个模块 = 一段 system prompt + 一个 `build_*_messages(...)` 把用户内容拼成消息列表。

| 文件 | 服务的功能 | 备注 |
|---|---|---|
| `__init__.py` | 空包标记 | — |
| `resume_parsing.py` | 简历解析：抽结构化信息 + 六维打分；标准文本由 `rubrics.render_rubric` 注入；缺证据维度出 null | 学生侧主解析提示词 |
| `profile_analysis.py` | 职业能力分析报告：六大模块（概况/优势/待提升…）的自由文本报告 | 简历链路报告 |
| `career_development.py` | 全面生涯发展报告（概况、能力画像、优势/短板、雷达数据…） | 另一份更全的报告提示词 |
| `job_extract.py` | 从招聘文本抽结构化岗位字段（title/company/city/industry/salary…） | 岗位抽取 |
| `job_portrait.py` | 岗位六维画像提示词（评"要求多高"，锚点来自岗位侧量表）；不含晋升/转岗（那是岗位信息，确定性解析） | 岗位画像 |
| `job_aggregate.py` | 把一组招聘综合成一张代表性画像卡；硬约束：不许编、显式说明丢弃的噪音、保留分歧 | 先聚合再评分（顺序 B） |
| `job_quality.py` | 招聘信息质量 A/B/C/D 评级（完整性/描述/要求明确度/薪资加权） | 质检闸门 |
| `industry_report.py` | 汇总岗位/行业数据生成结构化行业趋势 Markdown 报告 | 采集报告 |
| `link_enrich.py` | 链接字段解析：让模型从候选 XPath 菜单里**挑**定位式而非编造；读不到返回 null | L3 链接富化 |
| `career_path.py` | ~~职业发展路线规划~~ | **ORPHAN 当前无引用**，对应表与规划器已随模型重构删除，保留待复用 |
| `growth_plan.py` | ~~可执行成长计划~~ | **ORPHAN 当前无引用**，同上保留 |

---

## 五、知识库检索 RAG `core/rag/`

| 文件 | 职责 | 关键入口 |
|---|---|---|
| `__init__.py` | 空包标记 | — |
| `embeddings.py` | 向量文本/查询封装，转发 `llm.embeddings`；记录查询维度日志 | `aembed_query` / `aembed_texts` |
| `text.py` | 中文分词与检索文本构造：应用侧 jieba 分词后存 `search_text`，再由 PG tsvector 建全文索引（`simple` 配置不分中文，必须先分词） | `tokenize` / `build_search_text` / `to_tsquery_string` / `join_tokens` |
| `indexer.py` | 知识库入库：把知识条目向量化 + 写检索文本落 `career_knowledge` | `KnowledgeInput` / `index_knowledge` |
| `retriever.py` | 混合检索：向量路 + 关键词路分别召回，归一化分数后合并去重；可配置检索模式；命中结果带来源 | `search_knowledge` / `keyword_search` / `merge_hits` / `_vector_search` |

---

## 六、内容安全 `core/safety/`

| 文件 | 职责 | 关键入口 |
|---|---|---|
| `__init__.py` | 公开 API 导出 | — |
| `filter.py` | 启发式正则合规检查：就业歧视（性别/地域/婚育）、虚假承诺（保证录取、绝对化成功率）；自动追加免责声明；规则可在 `_RULES` 扩展 | `ViolationType` / `SafetyResult` / `ContentSafetyFilter` / `check_content` / `append_disclaimer` / `DISCLAIMER` |

---

## 七、对话智能体 `core/agent/`

> ReAct：`agent` 节点调模型 → 有 tool_calls 进 `tools` 节点执行 → 回 `agent`，循环到结束。只有 agent 节点带重试（tools 会写库，重试会重复产出）。

### 7.1 图与节点

| 文件 | 职责 | 关键入口 |
|---|---|---|
| `__init__.py` | 空包标记 | — |
| `langgraph_agent.py` | 按配置选策略、构建并编译 Agent 图的总装入口；组装模型与工具 | `resolve_strategy` / `build_agent_graph` / `compile_agent` / `build_agent` |
| `nodes.py` | 图内节点：`call_model`（调 LLM、注入运行时参数、记用量）、`execute_tools`（执行工具、把 `viz` 摘出放到 sink 不进上下文）、`should_continue`（是否继续调工具）；AgentState 状态定义；运行时参数由 config 注入而非全局变量（并发安全） | `AgentState` / `call_model` / `execute_tools` / `should_continue` |
| `resilience.py` | 与图结构无关的韧性策略：可重试异常清单（含 openai SDK 的超时/连接异常，它们不继承内置 `ConnectionError`）、重试策略构造、超时解析；抽出来避免 strategy↔agent 循环 import | `RETRYABLE_EXCEPTIONS` / `build_retry_policy` / `resolve_timeout` |

### 7.2 策略可插拔 `agent/strategies/`

| 文件 | 职责 |
|---|---|
| `__init__.py` | 策略注册表：按名字解析策略，写错名直接抛（列出可选值），不做静默回退；`available_strategies` / `resolve` |
| `base.py` | 推理策略抽象接口 `AgentStrategy`（"一种怎么想的图结构"，接口固定、实现可插拔）；节点名常量是对外契约 |
| `react.py` | ReAct 策略实现：两节点图逐字搬迁，零行为变化；只有 agent 节点重试 |

### 7.3 Agent 工具 `agent/tools/`（模型可调用，多数 0 LLM）

| 文件 | 职责 | 工具函数 |
|---|---|---|
| `__init__.py` | 工具列表汇总与按配置取工具 | `get_agent_tools` / `AGENT_TOOLS` |
| `jobs.py` | 岗位只读检索（0 模型）：按条件搜岗位、取单岗详情；筛选口径统一走 `domain` 服务，与管理端共用 | `job_search` / `job_detail` |
| `snapshot.py` | 用户画像只读：简历回填表单 + 最近快照六维分/五层；`user_id` 由运行时强制覆盖，模型无法越权看他人 | `user_snapshot` |
| `knowledge.py` | 知识库检索工具，转发 RAG | `career_knowledge_search` |
| `matching.py` | 六维对比（0 模型）：缺口分析、双岗对比；直接产雷达 `viz` 放 sink | `gap_analysis` / `job_compare` |
| `link_fetch.py` | 抓单个招聘链接返回结构化字段（0 模型）；复用 `link_enrich` 同一套 SSRF 守卫与缓存，不重写 | `link_fetch` |
| `report_tool.py` | 生成综合职业发展报告（含 Word 导出） | `generate_career_report` |
| `safety.py` | 内容安全工具：检查文本歧视/虚假承诺并追加免责声明 | `content_safety_check` |
| `search.py` | 职业信息检索（当前走内置知识库；预留接 SerpAPI/Tavily） | `web_search` |

---

## 八、对话非 Agent 链路 `core/chat/`

> 执行链：① 输入安全闸门 → ② 意图路由 → ③ ReAct Agent → ④ 输出合规 → ⑤ 可视化。本包实现 ② 的 L1 规则层与 ⑤ 的载荷，原则是"能走工作流就不用 agent"，命中规则 0 token 直接答。

| 文件 | 职责 | 关键入口 |
|---|---|---|
| `__init__.py` | 模块总说明，列出四子层定位 | — |
| `router.py` | L1 规则意图路由（纯函数、无 I/O）：关键词/实体抽取命中即走确定工作流，不进 agent；规则故意写窄，只认无过滤条件问法；L2 相似度未实现，L3 兜底走 agent | `L1Rule` / `RouteDecision` / `route` |
| `workflows.py` | 确定型工作流（只查 DB + 套规则，绝不调模型）：岗位目录、我的快照、我的匹配；新增流程=写函数→注册 `WORKFLOWS`→加路由规则 | `WorkflowResult` / `WorkflowContext` / `job_catalog` / `my_snapshot` / `my_matches` / `run_workflow` |
| `viz.py` | 可视化载荷契约与构造：`radar/bar/line/pie` 用 ECharts option，`table` 用 columns+rows；纯数据可落库；未知 kind 前端跳过 | `echarts_viz` / `table_viz` / `bar_option` / `radar_option` / `normalise_viz` / `is_valid_viz` |
| `sources.py` | 引用溯源载荷：回答凭什么这么说，按岗位/快照/工具/聚合计数生成结构化依据，落 `chat_messages.sources` | `job_source` / `snapshot_source` / `tool_source` / `aggregate_source` / `normalise_sources` |
| `stream_guard.py` | 流式输出与节点重试边界：记录每次尝试，避免 agent 节点重放导致 SSE/落库重复正文 | `AttemptTracker` |

---

## 九、简历画像流水线 `core/resume_agent/`

### 9.1 图、状态与数据结构

| 文件 | 职责 |
|---|---|
| `__init__.py` | 空包标记 |
| `state.py` | `ResumeState`：流水线在各节点间传递的字段（resume_id/user_id/file_path/raw_text/页数/截断标记/skip_extract 等） |
| `schemas.py` | Pydantic 解析结果模型：基本信息、意向、特质、各类经历/项目/竞赛/实践、软硬技能、教育、五层结构、六维评分；量程与 0.1 位校验 |
| `graph.py` | 主流水线 LangGraph：抽 PDF → 解析简历 → 映射五层 → 写六维分 → 画像向量化 → 生成报告 → 落库；含跳过抽取分支与继续判断 |
| `parse_graph.py` | 轻量解析子图：只做抽文本 + 解析 + 映射，供"仅解析"场景复用主图前三个节点 |
| `embedding_text.py` | 把五层画像拼成岗位侧同口径的向量文本（技能先过 `skills` 归一化，避免双方用词不一致拉低匹配） |
| `gap_fields.py` | 缺失维度补充表单规格：六维缺哪维就返回该维要填的内容（枚举，不是自评分数）；数据层，前端据此渲染、后端据此合并 |
| `supplement.py` | 缺维补充合并与单维重评：把补充内容合并回 `ParsedResume` 形状；已有分数维度不动，只对指定缺失维调一次 LLM 打分；"暂时没有"不调模型 |
| `visualization.py` | 学生侧六维雷达 ECharts option；量程跟随量表 `SCALE_MAX`，避免高分画出网格外 |

### 9.2 流水线工具 `resume_agent/tools/`

| 文件 | 职责 | 工具/函数 |
|---|---|---|
| `__init__.py` | 空包标记 | — |
| `pdf_text_extractor.py` | 同步 pdfplumber 抽 PDF 文本（在线程里跑，不阻塞事件循环），带字数上限 | `pdf_text_extractor` / `_extract_pdf_text` |
| `resume_parser.py` | 调 LLM 解析简历文本为结构化 JSON；剥代码围栏、按 schema 校验、日志脱敏 | `resume_parser` / `parse_resume_json` |
| `five_layer_mapper.py` | 把 `ParsedResume` 映射成五层画像（intention/traits/practice/soft_skills/hard_skills） | `map_to_five_layers` / `five_layer_mapper` |
| `score_deriver.py` | 写六维分数到 `DimensionScore` 表（先清旧分再写），区分学生/岗位画像类型 | `score_deriver` / `write_dimension_scores` |
| `profile_embedder.py` | 五层画像 → 1024 维向量 | `profile_embedder` |
| `report_builder.py` | 调 LLM 生成能力分析报告，追加免责声明 | `report_builder` |

---

## 十、岗位采集导入流水线 `core/job_agent/`

### 10.1 流水线图 `job_agent/graphs/`

| 文件 | 职责 |
|---|---|
| `__init__.py` | 空包标记 |
| `import_pipeline.py` | 主导入图：加载 → 清洗 → 去重 → 链接富化 → 质检 → 抽取 → 画像 → 落库；含多行合并与非空覆盖逻辑 |
| `crawl_pipeline.py` | 网页采集 + 行业报告图：搜索 → 富化 → 报告汇总；状态 `CrawlState` |

### 10.2 定时调度 `job_agent/scheduler/`

| 文件 | 职责 |
|---|---|
| `__init__.py` | 空包标记 |
| `adaptive_scheduler.py` | 基于 APScheduler 的异步自适应调度器：按来源变更率决定下次采集间隔 |
| `schedule_adjuster.py` | 间隔计算：高变更 >30% 缩短、低变更 <5% 拉长，冷启动默认 7 天；区间 1–60 天；判断是否到点 |
| `source_registry.py` | 采集来源注册表：按类型+标识生成 key，记录各来源上次数量/时间，支撑变更率计算 |

### 10.3 纯数据 / 规则层（不碰 DB、不调模型）`job_agent/` 根

| 文件 | 职责 |
|---|---|
| `aggregate.py` | 岗位聚合纯计算：分组、组输入拼装、薪资统计区间、综合卡校验归一化；不碰库不调模型，模型综合在工具层做 |
| `levels.py` | 等级划分：薪资阈值（跨度 ≥5× 改用本岗位 p33/p66 分位点）、文本依据初判、最小样本 ≥3 并入"不限"、终裁与等级归一化 |
| `field_groups.py` | 字段分组唯一真相：`JOB_INFO_FIELDS`（岗位事实，模型不许覆盖）与 `PORTRAIT_FIELDS`（模型精提画像，供匹配）；两套 payload 截取函数 |
| `career_fields.py` | 从自由文本确定性拆"晋升/换岗方向/所需证书"（A/B/C 列表），0 token，补模型静默失败的缺口 |
| `slices.py` | 大表切片：有序互斥穷尽的行区间、写小片 xlsx、生成 manifest（行区间/sha256/行指纹摘要）、完整性校验；供逐片人工确认导入 |
| `report.py` | 导入数据质量 Markdown 报告：评级分布、字段完整度、去重统计 |

### 10.4 流水线工具 `job_agent/tools/`

| 文件 | 职责 | 工具函数 |
|---|---|---|
| `__init__.py` | 工具汇总导出 | — |
| `data_loader.py` | 读 Excel/CSV 原始表：引擎探测、列名别名映射、帧归一化、行读取 | `load_excel_data` / `read_raw_table` |
| `schema_detect.py` | 列/体裁自适应：招聘海报 vs 职业发展路线表；额外列别名并入描述/要求；两阶段检测出体裁供质检选口径；纯函数 | `detect_schema` / `normalize_rows` / `merge_extra_columns` |
| `pre_cleaner.py` | 行级清洗：薪资标准化、去 HTML 标签、补空地址、行业名归一化、地址拆省市 | `clean_job_data` |
| `dedup.py` | 去重：身份键 + 相似度模糊重复判定，记录各阶段移除告警 | `deduplicate_jobs` |
| `url_safety.py` | 招聘域名白名单 + HEAD 探活（给模型工具用；**不是** SSRF 边界，SSRF 守卫见 `link_enrich/safety.py`） | `url_safety_check` |
| `web_collector.py` | 网络搜索采集：Tavily 或 DuckDuckGo Lite 双通道，解析 HTML 结果 | `web_collector` |
| `url_fetcher.py` | httpx 抓页面，BeautifulSoup 提正文，文本清洗截断 | `url_fetcher` |
| `job_extractor.py` | LLM 从招聘文本抽结构化字段，剥围栏、解析 JSON | `job_extractor` |
| `quality_judge.py` | LLM 给单条招聘 A/B/C/D 质量评级 | `quality_judge` |
| `job_aggregator.py` | LLM 把同组招聘综合成画像卡（可审计中间产物）；失败显式返回 `aggregate_ok=False` 不静默 | `job_aggregator` |
| `portrait_builder.py` | LLM 对综合卡评六维画像；解析模型键名、校验可用维度、拆重要度、归一化 outlook；失败重试与默认值兜底 | `portrait_builder` |
| `embedder.py` | 岗位文本 → 1024 维向量，失败优雅降级返回 None | `job_embedder` |
| `report_summarizer.py` | LLM 汇总采集数据出行业报告，解析 Markdown 章节，追加免责声明 | `report_summarizer` |
| `db_writer.py` | 落库：写原始行、写岗位画像、写匹配向量；经 domain 持久化服务 | `db_writer` |

---

## 十一、链接富化 `core/link_enrich/`

> 分层闸门（L0 发现 → 抓取 → 提取 → 合并；L2 模板 / L3 可选 LLM；L4 未做）。v1 编排零 LLM，L3 按需开启。

| 文件 | 层 | 职责 |
|---|---|---|
| `__init__.py` | — | 模块总览表（各层 token 成本与职责） |
| `urls.py` | L0 | 正则扫字段里的完整 URL，规范化、哈希、按 domain 去重分组；优先官方链接列 |
| `safety.py` | 守卫 | **真正的 SSRF 边界**：判公网可达，拦内网/元数据/容器服务；IP 分类与 DNS 解析；逐跳复检在 fetch 执行 |
| `fetch.py` | L1 | httpx 抓取：`follow_redirects=False` 每跳重过守卫、有界读响应体（超限标记截断）、`link_fetch_cache` 读写缓存、内容类型校验 |
| `extract.py` | L1 | 页面 → 结构化字段，零 LLM；优先级 JSON-LD(JobPosting) → og/meta → 正文；两条刻意不填：站点名不当公司、正文不硬拆薪资学历 |
| `xpath.py` | L2/L3 | 候选 XPath 生成（本地规则扫 DOM + 文本预览做菜单）、白名单安全校验（防 contains 全文档 DoS）、安全取值执行 |
| `templates.py` | L2 | XPath 模板仓库读写；入库前一律过校验；未命中只记 miss 不删，L3 学到新表达式时覆盖自愈 |
| `llm_extract.py` | L3 | 模型从候选菜单挑 XPath，落模板后同域零调用；三条不信任：只收菜单内表达式、值以本地重取为准、模型抄写值不信 |
| `merge.py` | L1 合并 | 链接值 vs 表格值确定性合并：表格优先、空位才补、冲突只记录不改写；枚举先归一化再比对；长文本不判冲突；记 provenance |
| `budget.py` | 闸门 | L3 调用数/token 预算：调用前判断、调用后记账；0/负数=不限，关 LLM 层用专门开关 |
| `service.py` | 编排 | 一次调用全流程：逐行发现 → 缓存命中 → 并发抓取（信号量限流）→ L1 提取 → 串行合并 → 聚合统计；DB 会话不并发使用 |

---

## 十二、人岗匹配 `core/matching/`

| 文件 | 职责 | 关键入口 |
|---|---|---|
| `__init__.py` | 匹配函数公开导出 | — |
| `job_matcher.py` | 匹配核心：岗位文本向量化、pgvector 召回、读学生快照冻结六维分与岗位维度分、按岗位类别取权重加权打分、技能重叠加分、同标题去重；量程/量表版本不一致防护；向量不可用时走规则/目录兜底并标记 | `match_user_to_jobs` / `match_user_to_jobs_detailed` / `match_user_to_jobs_with_fallback` / `compute_match_score` / `search_jobs_by_vector` / `embed_job` / `get_dimension_scores` / `get_dimension_weights` / `build_job_text` |

---

## 十三、空占位 `core/abilities/`

| 文件 | 状态 |
|---|---|
| `__init__.py` | 空文件，预留能力（ability）域，当前无任何实现，调用方不应依赖。 |

---

## 附：易混点速查

1. **两套 URL 安全**：`job_agent/tools/url_safety.py` 是域名白名单 + 探活的模型工具（未知域放行）；`link_enrich/safety.py` 才是 SSRF 网络边界（拦内网）。
2. **两套六维标准**：名称相同、标准分侧；学生评能力、岗位评要求，不可互推。量表唯一真相在 `dimensions/rubrics.py`。
3. **岗位信息 vs 岗位画像**：事实字段（公司/城市/晋升路径…）与模型精提画像分开，分组口径在 `job_agent/field_groups.py`。
4. **能工作流就不调模型**：`chat/router.py` L1 命中走 `workflows.py`（0 token）；复杂判断才进 `agent`。
5. **两处 ORPHAN 提示词**：`prompts/career_path.py`、`prompts/growth_plan.py` 当前无引用，勿误以为在用。
6. **向量维度**：全仓固定 1024 维；`llm/embeddings.py` 提前校验维度，避免 pgvector 写入报错。
