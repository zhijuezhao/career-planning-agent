from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Application
    app_name: str = "career-planning-agent"
    app_env: str = "development"
    app_debug: bool = True
    app_host: str = "0.0.0.0"
    app_port: int = 8000

    # Database
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/career_planning"
    database_echo: bool = False

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # 部署变量（由 docker-compose / 运维注入，应用自身不消费；声明出来是为了
    # 让 `.env` 能通过 pydantic-settings 的 extra="forbid" 校验 —— 否则整份
    # `.env` 会直接 ValidationError、后端启动失败）
    postgres_db: str = "career_planning"
    postgres_user: str = "postgres"
    postgres_password: str = ""
    redis_password: str = ""

    # JWT
    jwt_secret_key: str = "change-me-to-a-random-secret-key-in-production"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 1440

    # ── RAG 检索（#19，2026-10-22）─────────────────────────────────────────────
    #: ``hybrid``（默认：向量 + 中文关键词）或 ``vector``（历史纯向量行为）。
    #: 关键词路依赖 `career_knowledge.search_text`（jieba 分词后写入），
    #: 未回填时 tsv 为空 → 混合检索自动退化为纯向量，不会报错。
    retriever_mode: str = "hybrid"
    #: 混合检索的两路权重（各自 min-max 归一后再加权；两者不必相加等于 1，但建议如此）
    hybrid_vector_weight: float = 0.7
    hybrid_keyword_weight: float = 0.3
    #: 绝对相似度门槛（P1-1）：混合检索里 1 - cosine_distance < 该值的向量候选直接丢弃。
    #: 设为 0 可关闭（纯 min-max 模式）；默认 0.55 防止"绝对差异被 min-max 放大"。
    hybrid_min_similarity: float = 0.55
    #: 融合算法：rrf（默认，只看排名，抗量纲差异）或 weighted（旧的 min-max 加权，回滚用）
    retriever_fusion: str = "rrf"
    #: RRF 常数（常用 60）：score = Σ weight / (k + rank)
    rrf_k: int = 60
    #: embedding 超时（秒）：超时立即走关键词，不让降级路径比正常路径还慢
    rag_embedding_timeout_seconds: float = 3.0
    #: 连续失败 N 次后打开熔断，冷却期内直接跳过 embedding
    rag_embedding_failure_threshold: int = 3
    rag_embedding_cooldown_seconds: float = 60.0

    # ── LLM 供应商密钥的加密密钥（#7，2026-10-22）───────────────────────────────
    # 独立于 `jwt_secret_key`：此前两者共用同一个 seed，**轮换 JWT 会把 3 个供应商
    # 密钥一起打成解不开**（真实发生过，只能让管理员逐个重新保存）。
    # * 留空 = 回落到 `jwt_secret_key` 派生（与历史行为一致，老密文立刻可解）；
    # * 配了就优先用它，之后轮换 JWT 不再影响供应商密钥；
    # * 解密时主密钥与历史密钥都会尝试，所以"先上线解耦、后轮换 JWT"不会丢数据。
    # 生成建议：`openssl rand -hex 32`（与 JWT_SECRET_KEY 用**不同**的值）。
    secrets_encryption_key: str = ""

    # LLM - DeepSeek
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-chat"

    # LLM - Qwen
    qwen_api_key: str = ""
    qwen_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    qwen_model: str = "qwen-plus"

    # LLM - LongCat
    longcat_api_key: str = ""
    longcat_base_url: str = "https://api.longcat.chat/openai"
    longcat_model: str = "LongCat-2.0"

    # Embedding - 可配置 provider（EMBEDDING_* 优先；留空则回退 SiliconFlow 兼容配置）
    # 数据库列固定为 vector(1024)，切换 provider 时必须确认输出维度为 1024。
    embedding_api_key: str = ""
    embedding_base_url: str = ""
    embedding_model: str = ""

    # Embedding - 阿里云百炼（DASHSCOPE_*：与 EMBEDDING_* 二选一，走同一 provider 配置）
    dashscope_api_key: str = ""
    qwen_embedding_model: str = ""

    # Embedding - SiliconFlow（兼容回退）
    siliconflow_api_key: str = ""
    siliconflow_base_url: str = "https://api.siliconflow.cn/v1"
    siliconflow_embedding_model: str = "Qwen/Qwen3-Embedding-8B"

    # LLM Gateway
    llm_default_model: str = "deepseek"
    llm_fallback_order: str = "deepseek,qwen"
    llm_temperature: float = 0.7
    llm_max_tokens: int = 4096
    llm_request_timeout: int = 60

    # LangSmith
    langchain_tracing_v2: bool = False
    langchain_api_key: str = ""
    langchain_project: str = "career-planning-agent"

    # File storage
    upload_dir: str = "./uploads"
    max_upload_size_mb: int = 10

    # Resume parsing
    resume_max_text_chars: int = 15000
    #: 最多读多少页（2026-10-26 审计 F）：畸形/超长 PDF 不该长期占用 worker。
    #: 超出部分**丢弃并记 warn**，不报错 —— 简历超过 30 页基本是附件/作品集，
    #: 前 30 页足够画像，直接拒绝反而伤正常用户。
    resume_max_pages: int = 30
    #: 抽文本超时（秒）。pdfplumber 是同步库，超时只能"放弃等结果"（线程仍在跑完），
    #: 但接口能及时返回，不把整个请求拖死。
    resume_extract_timeout_seconds: float = 60.0
    #: 解析（LLM）超时（秒）。split 模式 = 1 次抽取 + 6 维**并发**打分；
    #: 单维 LLM 超时 60s 且会重试一次，实测大文件整体可超 150s（S13）。
    #: 因此上调到 300s；前端 `uploadResumeForParse` 设为 330s，始终大于这里。
    resume_parse_timeout_seconds: float = 300.0
    #: 上传限流（审计 I）：每用户每窗口允许的次数。空文本/坏文件也计数 ——
    #: 刷接口本来就是靠"失败也计数"挡住的。
    resume_upload_rate_limit: int = 10
    resume_upload_rate_window_seconds: float = 60.0
    #: 解析打分模式（C 方案，2026-11-18）：
    #: - `split`（默认）：抽取 1 次 + 逐维打分 6 次 → 证据可溯源、单维失败隔离；
    #: - `single`（回滚通道）：现状单次调用（五层+六维同出），无证据字段。
    #: 切换只需改 env `RESUME_SCORING_MODE`，无需回滚代码。
    resume_scoring_mode: str = "split"
    resume_llm_model: str | None = None

    # Chat agent（ReAct 循环）
    # 步数上限：LangGraph 的 recursion_limit。ReAct 每轮 = 模型调用 + 工具执行，
    # 太小会截断"多步查证"类问题，太大则可能反复调工具烧 token → 默认 12 步。
    chat_agent_recursion_limit: int = 12

    #: 推理策略（#12，2026-10-22）：目前只有 ``react``。
    #: 走 `core/agent/strategies/` 的注册表解析（学 Dify AgentStrategy 可插拔）；
    #: 写错名字会**直接抛**而不是静默回退 —— 否则"配置没生效"查不出来。
    agent_strategy: str = "react"

    # ── Agent 节点韧性（#11，2026-10-22）────────────────────────────────────────
    # 只对 **agent（LLM 调用）节点**应用重试；**tools 节点刻意不重试** ——
    # `generate_career_report` 会写 `report_records` 并生成 Word 文件，重试等于
    # 产出重复记录 + 重复文件，比"失败一次让学生重发"更糟。见 `langgraph_agent.py`。
    #
    # `max_attempts` **含首次**（3 = 首次 + 重试 2 次）；设 1 = 关闭重试。
    agent_retry_max_attempts: int = 3
    #: 首次重试前的等待秒数（后续按 RetryPolicy 的 backoff_factor 递增）
    agent_retry_initial_interval: float = 1.0
    #: agent 节点单次超时（秒）。**0 = 不设超时**（默认）。
    #: 为什么默认关：deepseek 的长回答 + 工具链可能超过 30s，本项目已经踩过
    #: "前端 30s 超时 < 后端同步解析 35–40s" 的坑（git f46a47f）。需要时用
    #: env `AGENT_CALL_MODEL_TIMEOUT=120` 之类显式打开，而不是给个拍脑袋的默认值。
    agent_call_model_timeout: float = 0.0

    # 单次导入行数上限（原 `_import_runner.IMPORT_MAX_ROWS` 硬编码 50）。
    # 流水线每行 3 次 LLM（质检/提取/画像）→ 上限就是"误点一次最多烧多少额度"的闸门。
    # env `IMPORT_MAX_ROWS` 可覆盖，默认 100。
    import_max_rows: int = 100

    # ── B3 切片（2026-10-03 用户拍板）────────────────────────────────────────────
    # 实测用户 524 行表每行约 6.3 秒（3 次 LLM）→ 整表一次要 ~55 分钟，
    # 一个后台任务跑不完，进程重启就丢进度；而且旧实现还会被 `import_max_rows` 截断。
    # 所以按行切成有序小片，逐片处理、**片间暂停等人工确认**（`awaiting_confirmation`）：
    # 既保证"不丢行"（清单 + 三层完整性校验），又让单批耗时/花费可控、可中断可续。
    #
    # 为什么默认 50：50 行 ≈ 5 分钟/片，失败重跑代价小；524 行 → 11 片。
    # env `IMPORT_SLICE_SIZE` 可覆盖。
    import_slice_size: int = 50

    # ── B4-c 聚合阶段（2026-10-03）────────────────────────────────────────────────
    # 最后一片落完之后，从 `job_raw_data` 读全量 → 按 `(岗位名, 等级)` 分组 →
    # 每组 1 次「综合画像卡」+ 1 次六维评分 → 写 `job_profiles`。
    # 单独一个开关是因为它是**唯一**一步"导入完还要再烧一批 LLM"的动作
    # （本表约 87 组 ≈ 174 次调用），出问题时可以关掉、先保原始数据。
    # 关闭后仍可用 `scripts/rerun_aggregate.py` 事后补跑。
    import_aggregate_enabled: bool = True

    # ── 岗位入库内容合规（2026-12-01）────────────────────────────────────────────
    # 默认开启：岗位 JD 写入前按 `core/safety/filter.check_job_posting` 检查，
    # 命中性别/地域/婚育歧视或虚假承诺则拒绝入库。
    # 设为 false 时跳过检查，仅用于紧急回滚（违规 JD 会重新入库）。
    job_posting_guard_enabled: bool = True

    # ── 行业 Agent（2026-12-06，F0）────────────────────────────────────────────
    # 总开关默认关闭：先建框架、跑 noop，再灰度开采集。
    agent_enabled: bool = False
    agent_require_review: bool = True
    agent_task_max_runtime_s: int = 1800
    agent_task_stale_after_s: int = 7200
    collect_max_items_per_task: int = 300
    collect_max_pages: int = 3
    collect_concurrency: int = 3
    collect_request_timeout_s: float = 20.0
    collect_domain_allowlist: str = (
        "shixiseng.com,www.shixiseng.com,zhipin.com,www.zhipin.com,"
        "zhaopin.com,www.zhaopin.com,fe-api.zhaopin.com"
    )
    collect_min_description_chars: int = 40
    collect_title_max_chars: int = 60
    # 一个采集任务的总时间预算（秒）。多目标叠加时防止跑到天亮；
    # 用尽即停并记录 stop_reason，已采到的样本照常入库。
    collect_task_time_budget_s: int = 900
    collect_quality_mode: str = "rule"
    # ── 浏览器采集（boss_browser，2026-12-09，S3）─────────────────────────────
    # 只在开发机/宿主机运行：采集开始时按需拉起一个带调试端口的 Chrome，结束后关闭。
    collect_browser_daily_cap: int = 300  # 每天最多打开多少个岗位详情页（列表页不计）
    collect_browser_port: int = 9222
    collect_browser_chrome_path: str = ""  # 留空 = 自动查找常见安装位置
    collect_browser_profile_dir: str = "./.chrome-profile"  # 采集专用配置目录（登录态保存在这里）
    collect_browser_state_file: str = "./.state/boss_browser_quota.json"  # 当日计数，跨进程共享
    collect_browser_start_timeout_s: float = 20.0
    # 部署形态差异只体现在这两项上（S4.3）：
    # - 开发机：留空即可，直接拉起本机 Chrome（有桌面、有真实显示器）。
    # - 容器内：chrome_path 指向 /usr/bin/chromium，
    #   extra_args 至少要有 --no-sandbox（容器默认禁止用户命名空间沙箱）
    #   与 --disable-dev-shm-usage（/dev/shm 默认只有 64MB，大页面会崩）；
    #   launcher 留空表示用 headless 模式，不需要虚拟显示器（要 headful 时填 "xvfb-run -a"）。
    collect_browser_extra_args: str = ""  # 空格分隔，如 "--no-sandbox --disable-dev-shm-usage --headless=new"
    collect_browser_launcher: str = ""  # 空格分隔的启动前缀，如 "xvfb-run -a"
    # 无窗口模式（2026-12-15 用户要求）：默认 headless，采集/登录都不在桌面上弹出 Chrome。
    # 关掉（false）才会出现可见窗口——除非要人工调试，否则不要关。
    collect_browser_headless: bool = True
    # 登录态文件：BOSS 的登录 Cookie 是**会话 Cookie**，浏览器一退出就丢，
    # 所以不能"导入一次就完事"，而是每次任务开始时按这个文件注入（见 S4.4）。
    collect_browser_cookie_file: str = "./.state/boss_cookies.json"
    # 宿主机登录桥（2026-12-15）：容器里弹不出可见窗口，登录窗口必须由宿主机进程拉起。
    # 桥的默认端口 8766，见 `backend/scripts/login_bridge.py`；容器经 host.docker.internal 访问。
    collect_browser_bridge_url: str = "http://host.docker.internal:8766"
    # 采集撞上登录墙/验证码/账号异常时自动叫桥弹窗（不然要人先点按钮）。关掉就只报错不弹窗。
    collect_browser_auto_login: bool = True
    # 弹窗后最多等你处理多久（秒）；超时就不等了，停任务报错，不挂死也不无限重试。
    collect_browser_human_wait_s: int = 300
    # 单个采集目标（关键词+城市）的总时间预算（秒）；到点带着已抓到的数据提前收手。
    collect_browser_target_time_budget_s: int = 600
    # 风控冷却锁（2026-12-15，借鉴 BossHunter platform_safety）：撞到验证码/拦截/频率限制后
    # 写一个带到期时间的锁文件，冷却期内新的采集任务直接退出，不去反复撞同一个风控。
    collect_browser_risk_lock_file: str = "./.state/boss_risk_lock.json"
    collect_browser_risk_cooldown_min: int = 10
    collect_browser_risk_cooldown_max: int = 25
    # ── 审批入库的边界（2026-12-15）────────────────────────────────────────────
    # 一批 200 条一次性送进管线 = 200 次 LLM 调用塞进一个事务，失败整批回滚。
    # 拆成小批：每批落一次库，失败只影响这一批。
    collect_review_batch_size: int = 25
    # 审批入库作业硬超时（秒）：LLM 卡住时不能一直占着"单飞"名额（否则后面所有审批都被挡）。
    # 到点取消并回滚，样本仍是待审状态，可重点通过。
    review_job_timeout_s: int = 1800
    # 抽取阶段的并发上限：串行 24 条要 2~3 分钟，并发 3 能压到 1/3，又不至于被平台限流。
    import_extract_concurrency: int = 3
    # 岗位聚合（每组 2 次 LLM）的并发上限与单次调用超时：
    # 以前 19 组串行要 290~350 秒；并发后落库仍串行，但等待时间大幅缩短。
    aggregate_concurrency: int = 3
    aggregate_llm_timeout_s: int = 120
    # 一个岗位组至少要几条真实招聘才生成画像（2026-12-16 用户从 10 降到 5）。
    # 低于这个数的组不生成空壳画像，样本留在 `job_raw_data` 里等下次补齐。
    aggregate_min_postings: int = 5
    # ── 配额补采：不够就回头补（2026-12-16 用户要求「自动凑够五条，不要空着」）──
    # 采完一轮算一次缺口，差几条就再按这个岗位名去采几条，直到凑满或触到下面的上限。
    collect_quota_fill_enabled: bool = True
    # 最多补几轮。补不到就带着明细停手（`stop_reason`），下次采集继续累，
    # 绝不能因为凑不满而无限循环 —— Boss 一直翻同一个关键词＝人工审核眼里就是异常流量。
    collect_quota_max_rounds: int = 3
    # 一轮里单个岗位组最多再要几条（= 阈值本身；多要的部分会被闸门/去重损耗掉）
    collect_quota_max_per_group: int = 5
    # 一轮最多补几个岗位组：全局缺口可能有几十个，一次全补会炸掉当天额度。
    collect_quota_max_targets: int = 8
    # 要 N 条就按 N×这个系数去抓：闸门会拒掉一部分、平台返回里也有重复。
    collect_quota_target_multiplier: int = 3
    # 人工审核通过后仍差条的组，自动再建一条补采任务（差几条补几条）。
    # 最多连补这么多层（原任务 depth=0 → 补采 1 → 补采 2 就停），
    # 防止"平台就是采不满"时无限建任务。0 = 不自动补，只提示缺口。
    collect_quota_followup_max_depth: int = 2
    industry_report_min_samples: int = 10
    # 登录态只从环境变量读取；不落库、不写日志、不自动续期。
    boss_cookie: str = ""
    zhaopin_cookie: str = ""

    # ── B5 技能维度（2026-10-03 用户拍板「A+B」）──────────────────────────────────
    # A：把 `key_skills` 拼进**岗位向量**（`job_matcher.build_job_text`）→ 负责召回；
    # B：单独算「学生技能 ∩ 岗位核心技能」命中率 → 负责可解释。
    # 这里是 B 的权重：与向量/六维**混合**（`base*(1-w) + hit_ratio*w`），
    # 而不是加第三项再归一化 —— 后者会改变既有的 0.4/0.6 比例、让历史分数不可比。
    # 设 0 = 只把命中情况写进 analysis、不计入总分（`w=0` 时与改动前逐字一致）。
    matching_skill_weight: float = 0.15

    # ── 量程严格模式（2026-10-25 十分制）────────────────────────────────────────
    # 学生快照与岗位画像的 `rubric_version` 不一致 = **两套量程混算**（旧 1–5 vs 新 1–10），
    # 比值会被系统性扭曲（旧画像 1.5–9.5 撞新画像 1–10），所以默认**直接拒绝**，
    # 并提示用户重建画像（设计稿 §6 / 评审 R2）。
    # 关掉时只标注 `analysis.scale_mismatch`，不拦匹配 —— 留给"临时救急"用。
    matching_strict_scale: bool = True

    # ── Link Enrich（B3-1，零 LLM）：表格里的链接字段 → 抓取 → 结构化提取 → 合并 ──
    # 总开关默认 **false**（主计划 §4.5）：先让代码上线但不出网，验证后再打开。
    link_enrich_enabled: bool = False
    # 每次导入最多富化多少行 / 最多抓多少个唯一 URL —— 双重闸门。行数防"一次误上传
    # 刷爆目标站"，URL 数防"一个备注格里塞了 50 条链接"。
    link_enrich_max_rows: int = 20
    link_enrich_max_urls: int = 30
    # 单 URL 抓取超时（秒）
    link_enrich_timeout_s: float = 20.0
    # 并发抓取数。太大会被目标站限流/封 IP，也会挤压事件循环。
    link_enrich_concurrency: int = 4
    # 抓取缓存有效期（小时）。默认 7 天：岗位页一周内基本不变，
    # 而"同一个文件重复导入"是最常见的操作，缓存能直接省掉整轮出网。
    link_enrich_cache_ttl_hours: int = 168
    # 单个响应的字节上限（2MB）。超过即截断并标记，避免超大页面吃光内存。
    link_enrich_max_bytes: int = 2_000_000
    # 从链接正文里最多取多少字符当 description（也是 B3-2 喂给模型的正文上限，
    # 主计划 §4.1 L3 定的就是 ≤4k 字符）
    link_enrich_max_text_chars: int = 4000
    # 重定向最大跳数。**每一跳都会重新过 SSRF 守卫**，见 `link_enrich/fetch.py`。
    link_enrich_max_redirects: int = 5
    # ── B3-2：L3（LLM 精简提取）的**独立开关**，默认 off ──
    # 为什么与 `link_enrich_enabled` 分开（2026-09-27 用户裁决 A）：零成本层（L0/L1/L2）
    # 与 LLM 层（L3）的风险完全不同 —— 前者只花流量、后者花 token。分开之后可以先只开
    # 零成本层跑一段时间，确认抓取质量与目标站限流情况，再单开这一层。
    link_enrich_llm_enabled: bool = False
    # LLM 预算（§4.5）。**0 或负数 = 不限制**；要彻底关掉 LLM 层请用上面的开关。
    # 花费规模由"这张表里有多少个不同域名"决定，那是上传者决定的，所以必须有闸门。
    # 超限只停止后续调用并标 `budget_exceeded`，**保留**已得到的规则结果。
    link_enrich_max_llm_calls: int = 10
    link_enrich_max_tokens: int = 50_000

    # Web search - Tavily
    tavily_api_key: str = ""
    tavily_base_url: str = "https://api.tavily.com"

    # HTTP / 日志（`.env.production.example` 里已文档化，这里必须真实接线，
    # 否则"配了却不生效"；见 2026-10-09 安全审计 M-6）
    #: 允许的跨域来源（逗号分隔）；**追加**在本地开发默认来源之后，不会挤掉 dev 前端
    cors_origins: str = ""
    #: 预留：当前版本未接线 TrustedHostMiddleware，设置它不会生效
    allowed_hosts: str = ""
    #: 留空 = 开发 DEBUG / 生产 INFO（与历史行为一致）
    log_level: str = ""
    #: 文件日志基名（按天轮转：`logs/app_YYYY-MM-DD.log`）
    log_file: str = "./logs/app.log"

    @property
    def cors_origin_list(self) -> list[str]:
        """开发默认来源 + `CORS_ORIGINS` 配置（去空、去重、保序）。"""
        defaults = ["http://localhost:5173", "http://localhost:3000", "http://localhost:5174"]
        configured = [item.strip() for item in self.cors_origins.split(",") if item.strip()]
        merged: list[str] = []
        for origin in [*defaults, *configured]:
            if origin not in merged:
                merged.append(origin)
        return merged

    @model_validator(mode="after")
    def _guard_production_jwt_secret(self) -> "Settings":
        """生产环境禁止用占位符/弱密钥启动。

        背景（2026-10-09 安全审计 P1-4）：`jwt_secret_key` 的默认值是公开的
        `change-me-...`；`.env` 一旦漏配，任何人都能用这个公开密钥伪造 admin token。
        所以生产直接**拒绝启动**（fail closed），而不是打条日志继续跑。
        """
        if self.app_env.strip().lower() not in {"production", "prod"}:
            return self

        secret = self.jwt_secret_key.strip()
        placeholder_markers = ("change", "your", "secret_key", "placeholder", "example")
        looks_placeholder = any(marker in secret.lower() for marker in placeholder_markers)
        if len(secret) < 32 or looks_placeholder:
            raise ValueError(
                "JWT_SECRET_KEY 未设置或仍是占位符/弱密钥，拒绝以 production 启动。"
                "请生成强随机值后写入 .env：openssl rand -hex 32"
            )
        return self

    @property
    def is_development(self) -> bool:
        return self.app_env == "development"

    @property
    def jwt_secret_fingerprint(self) -> str:
        """密钥指纹（8 位 sha256）：启动日志用它核对"这次跑的是哪把钥匙"，不泄露密钥。"""
        import hashlib

        return hashlib.sha256(self.jwt_secret_key.strip().encode()).hexdigest()[:8]

    @property
    def jwt_secret_looks_weak(self) -> bool:
        """开发态告警用：长度不足或含占位词。生产态由 `_guard_production_jwt_secret` 直接拒绝。"""
        secret = self.jwt_secret_key.strip()
        markers = ("change", "your", "secret_key", "placeholder", "example", "dev-secret")
        return len(secret) < 32 or any(marker in secret.lower() for marker in markers)

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    # 两份 env 叠加（2026-11-22 安全整改 F1）：
    # 根 .env 提供 docker 那套 POSTGRES_*/REDIS_PASSWORD/EMBEDDING_*；
    # backend/.env 提供本地直连的 DATABASE_URL/REDIS_URL 与本地专用 JWT 密钥，后者覆盖前者。
    # 用绝对路径，彻底消除「从哪个目录启动就加载哪份 .env」的问题。
    _BACKEND_DIR = Path(__file__).resolve().parents[1]   # backend/
    _REPO_ROOT = Path(__file__).resolve().parents[2]     # 仓库根

    model_config = {
        "env_file": (_REPO_ROOT / ".env", _BACKEND_DIR / ".env"),
        "env_file_encoding": "utf-8",
    }


@lru_cache
def get_settings() -> Settings:
    return Settings()
