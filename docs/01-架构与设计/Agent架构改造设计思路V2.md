# 学生职业规划系统・Agent 架构改造设计思路 V2

> **⚠️ V3 修订摘要（2026-10-22，按本文档实施 A+B 档后回写）**
>
> 本文档的**方向**（确定性优先、不全量多 Agent 化）经实施验证成立；但下列 6 处**具体方案有误**，
> 实现时已按修正版落地，逐步台账见 `docs/改造执行记录.md`：
>
> 1. **全量测试数是 1731（收集）/ 1721 passed**，本文档里的 "621" 是过期数字，已全部替换。
> 2. **#10 Checkpointer 降级为「按需触发」**：`chat_messages` 已经提供了续聊能力（`chat.py` 每轮重建上下文），
>    真正缺的只有"中断点/回放"。且落地要解决 6 个风险：`psycopg` 第二套驱动与 URL 转换、
>    `--workers 4` 下并发 `setup()` 的 DDL 竞态、全量历史 + checkpointer 造成**消息重复**、
>    会话删除后 checkpoint/PII 泄漏、blobs 无保留期、同 thread 并发写冲突。
> 3. **#11 三处修正**：`RetryPolicy` **没有 `delay` 字段**（是 `initial_interval`）；
>    **tools 节点禁止重试**（写库+落文件的工具重试=重复产出）；`timeout=30.0` 改为**默认不设**。
>    `retry_on` 必须包含 openai SDK 异常，否则重试永不触发。
> 4. **#19 中文检索方案必须换**：`to_tsvector('simple', 中文)` 无分词 → 关键词召回恒为 0。
>    改为应用侧 `jieba` 分词 + `tsv` STORED 生成列 + GIN（`pgvector/pgvector:pg17` 镜像不含 zhparser/pg_bigm）。
> 5. **#20 cross-encoder 精排删除**：无 `torch`、画像仅 ~82 条、规则精排已确定性可解释。
> 6. **#13 本轮只做 L1**（`my_snapshot` / `my_matches` 两条 0 token 工作流）；L2 embedding 语义路由**暂缓**。
>
> 另新增 4 条问题：#29 依赖可复现性、#30 长会话无裁剪、#31 本地 env 生产态、#32 管理端导入总览口径缺口。

> **定位**
>
> ：承接《项目问题与解决方案汇总表.md》的结论，基于对现有代码的逐文件核查 + LangGraph/CrewAI/Dify/RAGFlow 框架调研，给出
>
> **落到具体模块的修改设计思路**
>
> 。
> **日期**
>
> ：2026-10-21
> **红线**
>
> ：#8 身份参数强制注入不削弱；#27 全量测试（**1731** 个，以 `pytest --collect-only` 为准）每步回归。



***

## 一、现状盘点（基于代码逐文件核查）

### 1.1 分层架构（已确认）



```
浏览器（Vue3 学生端/管理端）
   │ HTTP / SSE
Nginx（反代 + 静态 + 流式）
   │ /api/
FastAPI 五层：api → core → domain → infrastructure → schemas
   ├── PostgreSQL 17 + pgvector（岗位/画像快照/简历/报告/用户/会话）
   ├── Redis 7（缓存）
   └── LLM 网关（deepseek / longcat / qwenai，密钥加密存储）
```

### 1.2 现有的三个 LangGraph 图（关键事实）



| 图        | 文件                                            | 形态                      | 现状                                                                                                                                           |
| -------- | --------------------------------------------- | ----------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| 对话 Agent | `core/agent/langgraph_agent.py` + `nodes.py`  | 2 节点 ReAct（agent↔tools） | 依赖经 `config["configurable"]` 注入（llm/tools\_by\_name/db/user\_id/viz\_sink）；身份参数 `_inject_runtime_args` 强制覆盖（红线 #8）；工具异常回给模型自纠；viz 摘除不烧 token |
| 简历解析图    | `core/resume_agent/parse_graph.py` + `tools/` | 独立图（五层映射 / 打分 / 报告）     | 已是 "单用途子 Agent"，可复用                                                                                                                          |
| 岗位采集图    | `core/job_agent/graphs/` + `scheduler/`       | 独立图（采集 / 导入 / 去重 / 质量）  | 离线管道，与对话链路隔离                                                                                                                                 |

### 1.3 chat 链路现状（已确认）



```
输入安全闸门 → chat/router.py:
   L1 规则/关键词（0 token）→ 命中走确定型工作流（core/chat/workflows.py，现仅 job_catalog）
   L2 embedding 相似度（未实现）
   L3 都没中 → 既有 ReAct agent（零行为变化）
输出合规 → 可视化（viz 落库 chat_messages.viz 列，前端可恢复）
```

chat 消息落库走 `domain/services/chat_service.py`（ChatSession/ChatMessage，含 tokens\_used/model\_used/viz）。

### 1.4 检索与匹配（已确认）



* 检索：`core/rag/retriever.py` 单一向量（career\_knowledge 表，pgvector cosine），可选 category 过滤。

* 匹配：`core/matching/job_matcher.py` 向量相似度（约 40%）+ 六维规则（约 60%）精排，加权逻辑写死在模块内。

### 1.5 与汇总表的差距对照

汇总表 28 项中 ✅ 已解决 12 项；待改造核心落在：P0（#10 #11）、P1（#12 #13 #28）、P2（#19 #20 #21）、P3（#14 #15 #16 #17）。



***

## 二、调研结论：主流 Agent 框架设计思路（补充版）

### 2.1 LangGraph（图编排 / 多 Agent 官方模式）



* 底座：StateGraph + Shared State + Reducer、节点级 `retry_policy`/`timeout`/`error_handler`、`AsyncPostgresSaver` Checkpointer、`interrupt` 人工介入、子图、并行汇合。

* **多 Agent 官方两条路线（2026 版文档）**：

1. **Supervisor 模式**（`langgraph-supervisor` 包，`create_supervisor`）：自动给每个子 Agent 生成 `transfer_to_xxx` / `transfer_back_to_supervisor` 工具，由 supervisor（LLM）在领域层做路由。

2. **Handoff 手工模式**（多子图 + `Command.PARENT`）：多个独立 agent 作为图中节点，用 handoff 工具在节点间跳转；**代价是跨 agent 消息传递必须显式设计**，传错即上下文畸形或膨胀。

* 参考实现：subagents-personal-assistant（supervisor 只看高层工具，把路由决策与 API 细节解耦）。

### 2.2 CrewAI（角色分工 / 流程编排）



* 四对象模型：Agent / Task / Crew / Process。

* 三种流程：**Sequential**（按定义顺序执行，固定流程用）、**Hierarchical**（manager agent 调度 / 监督 / 整合，可动态调整；代价是多一层 LLM 调用 + token + 耗时，临场判断才用）、Parallel。

* 决策矩阵（社区实践）：流程固定 → Sequential；流程需临场判断 → Hierarchical。**多数业务流水线用 Sequential 就够，不必上 manager。**

### 2.3 Dify（工作流 + Agent 节点混排 / 策略模式）



* 核心概念：**Agent Node 把固定流中的某步交给 LLM 自主决策；Agent Strategy 是可扩展模板，定义标准化的输入 / 输出格式**。策略可插拔：Function Calling / ReAct / CoT / ToT / GoT。

* 实现路径：`AgentNode._run() → AgentStrategyResolver.resolve(provider, strategy_name) → PluginAgentStrategy`；`agent_mode` 配置 dict 指定 `"strategy": "react"`。

* 平台化：四层架构（入口 / 图引擎 / 节点工厂 / 节点）、Layer（配额 / 限流 / 可观测）、DSL 即代码、队列 + 事件驱动。

### 2.4 RAGFlow（数据管道 / 检索精度）



* 管道：Knowledgebase→Document→Task→chunk；模板分块 + Parent-Child。

* 混合检索（向量 + BM25）加权合并、cross-encoder rerank、**引用溯源**（回答带依据来源）。

### 2.5 提炼：企业级 Agent 四要素



```
企业级 Agent = 编排（图）× 数据（管道）× 协作（角色分工）× 平台（可观测/人工介入/配额）
```



***

## 三、核心设计判断（选型结论，最重要的一节）

### 3.1 不要全量多 Agent 化 —— 采用 "确定性路由 + 可插拔策略 + 按需子图" 混合架构

汇总表 #13 建议拆 ResumeParser / Matcher / ReportWriter / Chat 四角色。**核查代码后建议修正该方案**：



| 角色           | 现状事实                                           | 建议                                       |
| ------------ | ---------------------------------------------- | ---------------------------------------- |
| ResumeParser | **已经是独立图**（resume\_agent/parse\_graph.py）      | 保持独立图，不并入对话链路                            |
| Matcher      | 纯确定性 service（matching\_service + job\_matcher） | **不要 Agent 化**——LLM 化只会加 token、加不确定      |
| ReportWriter | 纯确定性 service（report\_service）                  | 保持 service；把 "该不该生成 / 生成哪些" 的**决策点**交给策略 |
| Chat         | 现有 ReAct 图 + L1 路由                             | 升级为 "路由 + 策略"                            |

**理由**：



1. 确定性的东西 Agent 化 = 用 LLM 重新实现已写好的规则，成本 / 风险倒挂（违背 "能走工作流就不用 agent" 的既定原则）。

2. 真正的多 Agent 协作收益在 "需要 LLM 判断的任务"：意图路由、任务规划、报告结构决策。这些用**策略 + 按需子图**表达即可。

3. 红线 #8（身份强制注入）在 agent 越多时越难保证，**少建 agent 本身是安全收益**。

### 3.2 协作拓扑选型



* **离线流水线**（上传简历→匹配→报告）：本质是 Sequential；但其中 Parser 已是子图、Matcher/Report 是 service → **用 "路由编排 + 子图 /service 调用" 实现，不需要 supervisor LLM**。

* **在线对话**（查岗位 / 生成报告 / 问知识库 / 闲聊）：意图域有限且已规则化（L1 已有成功先例 + 82 岗位分类学），**优先扩展 L1/L2 确定性路由**；确实复杂的开放任务（如 "帮我规划三年成长路径"）才进 ReAct / PlanExecute 策略。**暂不引入 supervisor LLM 节点**（每轮多一次 LLM 调用，学生项目成本不划算；若未来场景复杂化，再在路由层叠加 `create_supervisor` 子图，接口留好）。

* **结论：本项目正确形态 = Dify 式 "工作流 / 路由 + Agent 节点（策略）" 混排，而非 CrewAI 式全角色 agent 流水线。**

### 3.3 Checkpointer 与 chat\_messages 双写问题（#10 的关键细节）

现状 `chat_service.save_chat_message` 手动落库（含 viz /tokens\_used/model\_used，前端靠它恢复会话与图表）。接入 `AsyncPostgresSaver` 后两者并存，职责必须划分：



| 存储                     | 职责                                     | 何时写           |
| ---------------------- | -------------------------------------- | ------------- |
| checkpoints（LangGraph） | **运行时技术状态**：thread 内消息、step 数、中断点、子图状态 | 节点每次执行后自动     |
| chat\_messages（现有）     | **面向用户的内容记录**：角色 / 正文 /viz/token/ 模型   | API 层落库（现状不变） |


* `thread_id = f"user-{user_id}-{session_id}"`（汇总表 P0-1 原案），session\_id 是两者关联键。

* **恢复会话策略（关键决策）**：会话历史展示仍读 chat\_messages（有 viz/role 结构）；**续聊的状态恢复只认 checkpointer**（thread 不存在则按 "新会话 + 从 chat\_messages 重建首条 human 消息" 兜底，避免双写打架）。

### 3.4 策略化接口（#12，学 Dify AgentStrategy）



```
core/agent/strategies/
├── base.py          AgentStrategy(ABC): name / build_graph(llm, tools, runtime) -> StateGraph
├── react.py         ReActStrategy（现状 2 节点图迁移，零行为变化）
├── plan_execute.py  PlanExecuteStrategy（新增：planner → executor → [replan]）
└── __init__.py      STRATEGY_REGISTRY / resolve(name)（学 Dify AgentStrategyResolver）
```

`build_agent_graph` 改为：读策略名 → `resolve` → 建图。策略名来源：`settings`（默认 react）→ 可选 DB 覆盖（llm\_config 表已有模型配置，可加 strategy 列）。



***

## 四、分模块改造设计（具体到 "怎么处理"）

### P0-1 对话持久化（#10）→ `core/agent/langgraph_agent.py`、`api/v1/chat.py`

**处理**：



1. 新增 `infrastructure/checkpointer.py`：懒初始化单例 `AsyncPostgresSaver`（FastAPI 应用启动时 `from_conn_string` + `setup()`，关闭时 `close()`；不要每次 invoke 新建连接）。

2. `compile_agent(..., checkpointer=saver)`（汇总表原案）。

3. `chat.py` invoke 处传 `thread_id=f"user-{user_id}-{session_id}"`。

4. 会话恢复：见 3.3 双写策略。

**验收**：重启后端后同一 session 可接续；checkpoints 表有数据；前端会话历史展示不变。

**回滚**：去掉 compile 参数即可。

### P0-2 节点韧性（#11）→ 同一文件

**处理**：`add_node("agent", call_model, retry_policy=RetryPolicy(max_attempts=3, retry_on=(TimeoutError,), delay=1.0), timeout=30.0)`；tools 节点同理（汇总表原案，注意 max\_attempts 含首次）。

**验收**：人为制造超时，观察自动重试后继续；全量测试回归。

**回滚**：配置回退。

### P1-1 推理策略化（#12）→ 新增 `core/agent/strategies/`

**处理**：



1. 按 3.4 建 `AgentStrategy` 接口与注册表。

2. `ReActStrategy`：把现有 `build_agent_graph` 原样迁入，**行为不变**。

3. `PlanExecuteStrategy`：planner（LLM 出 plan）→ executor（每步可调工具）→ 检查是否 replan；State 增加 `plan: list[str]`、`step_index`。

4. `langgraph_agent.build_agent_graph` 改为 `resolve(strategy_name).build_graph(...)`。

**验收**：配置切 react/plan\_execute，节点函数零改动；react 行为与现状逐字一致。

**回滚**：保留原 `build_agent_graph` 分支，配置回退 react。

### P1-2 任务路由与 "按需子图"（#13 修正版 + #28）→ `core/chat/router.py`、`core/agent/`

**处理**：



1. **扩展 L1 规则表**：新增 "生成报告 / 岗位匹配 / 简历解析 / 成长规划" 等任务型意图的正则（沿用现有纯函数 `route()` 模式，0 token，可单测）。

2. **L2 语义路由**（汇总表未实现的层）：embedding 相似度 + 预设意图模板，命中即走对应处理；用现有 `aembed_query`，成本可控。

3. **执行端**：

* 确定型 → 走 `workflows.py`（新增工作流函数 + 注册 + 规则，契约不变）。

* 复杂任务（报告 / 规划）→ 走 PlanExecute 策略或子图；**子图复用 resume\_agent（简历解析）**，报告走 service。

* 闲聊 / 开放问题 → ReAct。

1. **上下文隔离（#28）**：每个策略 / 子图**单一角色 prompt + 短上下文 + 角色开头锚定**；工具返回前裁剪（viz 摘除已实现，再补 "长文截断 + 关键字段保留"），防止注意力稀释。

2. **红线迁移**：`_inject_runtime_args` 抽成公共函数（`core/agent/injection.py`），所有策略 / 子图的工具执行点统一调用 ——**不因多策略而削弱**。

**验收**：任务型意图命中率提升；端到端产出与现状一致（回归 1721 测试）；身份注入单测保持绿。

**回滚**：路由规则可单条删除；子图入口保留原单 Agent 兜底。

### P2-1 混合检索（#19）→ `core/rag/retriever.py` + migration

**处理**：



1. `career_knowledge` 增加 `tsv` 生成列（或 tsvector 列 + GIN 索引），用 `to_tsvector('simple', title || ' ' || content)`。

2. `retriever.py` 增加 `keyword_search()`（`plainto_tsquery`，limit=top\_k\*2）；`hybrid_search()` 并行执行两个检索，分数归一化后加权合并（默认 0.7 向量 + 0.3 关键词，权重进 settings 可配置）。

3. 返回统一 `SearchHit{id,title,content,category,score,source}`（`source` 标记 vector/keyword/hybrid，供溯源用）。

4. 保留纯向量入口（回滚开关：`RETRIEVER_MODE=vector|hybrid`）。

**验收**："Python 后端" 类精确词命中率提升；混合排序合理；切回 vector 行为不变。

**回滚**：配置切回纯向量。

### P2-2 精排可切换（#20）→ `core/matching/`

**处理**：



1. 新增 `rerankers/base.py: Reranker(ABC).rerank(hits, profile, ...) -> ranked`。

2. `RuleReranker`：现有六维规则 40/60 逻辑原样迁入（默认）。

3. `ModelReranker`：cross-encoder（本地部署，如 bge-reranker；用户环境双 RTX3090 可跑），接口同构。

4. `job_matcher.py` 的匹配入口改为 `RERANKER=rule|model` 配置切换；RuleReranker 保持行为逐字一致。

**验收**：两精排器可切换；切换后结果对比文档化；默认行为不变。

**回滚**：配置回 rule。

### P2-3 引用溯源（#21）→ `report_service.py`、`chat_service.py` + 表

**处理**：



1. `report` / `chat_message` 增加 `sources JSON` 列（或复用现有 JSON 字段）：`[{job_id, snapshot_version, basis_fields[], source(knowledge|job|hybrid)}]`。

2. 报告 / 回答生成时由 service 回填依据（岗位 id + 画像快照版本 + 命中依据字段）；AI 回答中附 "来源" 提示。

3. 前端报告 / 会话页展示来源引用。

**验收**：每条关键结论可追溯到岗位记录与快照版本；旧数据 sources 为空不报错。

**回滚**：字段可选，前端无感。

### P3-1 可观测（#14）→ `infrastructure/`

**处理**：在 `infrastructure/langsmith.py` 基础上，或新增 `core/agent/tracing.py`：LangGraph `on_chain_end` / 节点回调采集 节点名 / 耗时 / 输入输出摘要 / 错误 → 落库 `agent_trace` 表；SSE 与前端不感知。

**验收**：一次对话在 trace 表可回放完整节点序列。

**回滚**：回调不挂载即可。

### P3-2 配额预占 - 扣减（#16）→ `core/llm/gateway.py`

**处理**：学 Dify LLMQuotaLayer——`gateway` 包一层：调用前查配额（预占）、成功后按 usage 扣实际（`usage.py` 已有统计基础）；超配额直接拒绝并提示。

**验收**：超限请求被拦；token 用量可查。

**回滚**：Layer 不启用即原行为。

### P3-3 人工介入（#17）→ `langgraph_agent.py`

**处理**：PlanExecute / 报告子图在报告生成前加 `human_approve` 节点，`compile(interrupt_before=["human_approve"])`；API 提供 "确认 / 修改 / 拒绝" 续跑端点（`Command(resume=...)`）。

**验收**：报告生成前暂停，确认后继续。

**回滚**：不配置 interrupt\_before。

### P3-4 工作流 DSL（#18，远期）

**处理**：把 "路由规则 + 策略 + 子图拓扑" 导出为 JSON/YAML 配置（Dify DSL 思路），`router`/`registry` 读配置构建。**本期只做配置化的字段设计，不做画布。**



***

## 五、改造路线图与里程碑



```
M1（P0，0.5~1 天）→ M2（P1，3~5 天）→ M3（P2，2~3 天）→ M4（P3，按需）
#10 #11（地基）     #12 #13 #28（骨架）   #19 #20 #21（精度）   #14 #15 #16 #17（平台）
```



| 阶段 | 出口标准                                | 回滚兜底                     |
| -- | ----------------------------------- | ------------------------ |
| M1 | 重启不丢对话；节点自动重试                       | 去掉 compile 参数 /retry 参数  |
| M2 | 策略可切换、节点零改动；任务路由命中；四角色独立可测；1721 测试全绿 | 配置回退 react / 规则单条删除      |
| M3 | 精确词命中率提升；精排可切换；溯源字段落库               | 配置切回 vector /rule        |
| M4 | trace 可回放；配额生效；报告前人工确认              | 不挂载 Layer / 不配 interrupt |

## 六、红线与回归清单



* [ ] \#8：`_inject_runtime_args` 抽公共模块，所有策略 / 子图统一调用，身份参数永不给模型。

* [ ] \#27：每步改造跑全量 1721 测试；新增改造项补单测（路由规则、策略切换、混合检索、溯源字段、checkpointer 恢复）。

* [ ] 双写一致性：checkpoints 与 chat\_messages 职责分离，会话展示行为不变。

* [ ] 默认路径零行为变化：react 策略、rule 精排、vector 检索在未配置时与现状逐字一致。
