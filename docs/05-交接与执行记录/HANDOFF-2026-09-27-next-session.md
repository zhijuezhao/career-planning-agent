# 交接：岗位↔公司多对多（任务 1–5）—— 2026-09-27 会话结束点

> 本文是**新对话的入口**。用户要求：**挨个任务做，做完由他审核**；遵守 D5
> （实现 → 档 1 证据 → 等「过」→ 精确 `git add` → 一次 commit），**严禁 `git add -A`**。

---

## 一、一句话现状

**任务 1–5 + P4 + P5 + P6 三步（B3-1 / B3-2 / B3-3）+ §31.11 两项 + 「原始数据不存不合格岗位」
+ P8 卫生项均已提交**：`0ef35ba`、`9e419c5`、`c0becc5`、`54996a3`、`dc94057`、`052b6ba`、
`0e70444`、`3cddb25`、`1f913b1`、`8bb99b5`、`e0d1508`、`86c2bc8`、`1783c0c`、`318aa04`、
`6f25c69`、`38759f4`。
用户**清空了全部岗位/原始/导入记录数据**（库是空白起点，等新的含公司表）。
**2026-09-30 起质检 D 级（不合格）岗位不再写入 `job_raw_data`**（用户要求，见计划 §34）——
原始数据表里只有通过质检的行；D 级的原因仍留在工单 `errors` 里。

**P8 卫生项已完成并提交 `38759f4`**（2026-09-30，见计划 **§35**）：
四项里**两项实测已经不存在**（577 个测试 CSV 已清零、报告孤儿已清零），
另两项已处理 —— 删掉死代码 `core/agent/base.py`（生产零调用点）、
并移除**从未被使用**的 `uploads` 命名卷（含 `docker-compose.yml` 两行）。

**P6 第二步（B3-2：L2 XPath 模板 + L3 LLM 精简提取）已提交 `86c2bc8`**（见计划 **§31**）。
这一轮把链接富化从"零成本层"扩到"**可选的 LLM 层**"：模型只在**每个域第一次**遇到时被
调用一次，产出可复用的定位式落 `link_xpath_templates`；同域后续页面**零调用**。
**L4（冲突裁决）本批未做**（用户裁决 A，理由见 §31.1）。

**P5 余下**：学生端 viz 渲染（`frontend/student/**` 在 D6 不动清单、正被别人重构 → 留 TODO）、
**晋升/换岗（画像相似度，用户要求等岗位端开发完成后落地）**。
**P6 余下**：只剩 **L4 冲突裁决** —— 用户 2026-09-29 裁决**等含链接的真实数据到位后重开**。
**B3-3 已完成并提交 `1783c0c`**（2026-09-29，见计划 **§32**）：导入页「链接富化」列 + 专用弹窗，
并顺带拆开 `budget_exceeded`（URL 上限 / LLM 上限）与新增 `rows_fields_filled`。
**§31.11 两项也已完成并提交 `318aa04`**（2026-09-29，见计划 **§33**）：
① 地域短名按 `kind` 收敛到正确**级别**（区级/链式不再产生筛不到的残值）、
② 候选定位式改 ASCII 词元匹配（**更正了本节原文里 ② 的错误诊断**，见 §33.5）。

**⚠️ 下一步尚未指派**（用户只说了「过」，没点下一项）。候选方向与我的建议见 §十。

---

## 二、先读什么

| 序 | 文件 | 看哪 |
|---|---|---|
| ① | `docs/superpowers/plans/2026-09-23-admin-batch2-link-enrich.md` | **§22**（多对多模型 / 任务 1–5 / 待裁决 / 环境坑）；往前 §16 P1b、§17 P2、§18 删岗位 500、§19 C1、§20 P4a、§21 P4b |
| ② | `docs/HANDOFF-2026-09-26-agent-chat-import.md` | §五 进度表、§八 测试基线、§九 运维备忘（含"`test_api` 会解绑 `job_portrait`"） |
| ③ | 本文件 | 提交记录、下一步、库/环境现状、坑 |

---

## 三、提交记录

| commit | 内容 |
|---|---|
| `38759f4` | **P8 卫生项**：删死代码 `core/agent/base.py`（生产零调用点）+ 移除**从未被使用**的 `uploads` 命名卷（含 `docker-compose.yml` 两行，⚠️ 该文件是 D6、且当时有他人的未提交改动 → 只用 `git apply --cached` 提交我那两处） |
| `6f25c69` | **原始数据不存不合格岗位**：质检 D 级行不写 `job_raw_data`（+ 清掉 `is_active` 死件：过滤参数/响应字段/「状态」列/「非活跃」计数）。⚠️ **本笔有一半是他人当天改好但未提交的实现**，本笔是"验证 + 补齐"，见计划 §34.1 |
| `318aa04` | **§31.11 两项**：① 地域短名按 `kind`（省/市）收敛到正确级别（区级/链式不再产生筛不到的残值）② 候选定位式改 **ASCII 词元匹配**（`org` 不再命中 `Georgia`）—— **并更正了 §31.11 ② 的错误诊断** |
| `1783c0c` | **P6 第三步 / B3-3**：导入页 enrich 统计专门展示（「链接富化」列 + 专用弹窗）+ 拆 `budget_url_exceeded`/`budget_llm_exceeded` + 新增 `rows_fields_filled`（前端为主，**零 DDL、接口零改动**） |
| `86c2bc8` | **P6 第二步 / B3-2**：L2 XPath 模板 + L3 LLM 精简提取（每域一次）+ 白名单安全校验 + 独立开关与预算 + 全仓第一个 token 计量 |
| `e0d1508` | **P6 第一步 / B3-1**：链接富化 v1（L0 发现 + L1 抓取/提取 + SSRF 守卫 + 缓存 + 预算 + 落库，零 LLM）+ C4 `link_fetch` 工具 |
| `8bb99b5` | **P5 第二步**：工具 → viz 打通（`_split_tool_viz` + `viz_sink`）+ `gap_analysis`/`job_compare` + 雷达真机渲染验证 |
| `1f913b1` | **P5**：岗位侧六维改读画像 + 多序列雷达 option + 管理端注册雷达组件 |
| `3cddb25` | **P5**：六维口径统一 + 两套可迭代评分标准（学生能力侧 / 岗位能力侧） |
| `0e70444` | **P4/C2**：零成本只读工具 `job_search` / `job_detail` / `user_snapshot`（0 LLM）+ 身份注入硬化 |
| `052b6ba` | **任务 5**：真栈验收脚本 + 收尾写档（14/14） |
| `dc94057` | **任务 4 续**：级联选项改用官方行政区划参考数据（34 省 / 384 市，短名口径） |
| `54996a3` | **任务 4**：公司规模/省市 + 岗位招聘级字段 + 省→市级联筛选 |
| `a672f0d` | docs：任务 3 状态翻成已提交 + 交接文档入库 |
| `c0becc5` | **任务 3**：岗位唯一键收回单键 `(title_key)` + 删 `company_id` 列（`apply_ddl.py` 补删除能力） |
| `9e419c5` | **任务 2**：写入/读路径切到多对多（本会话开头补交，原 11 文件 + 计划文档 §22） |

> 当前 HEAD = **`38759f4`（P8 卫生项）**。工作区里**已无**属于这些任务的未提交改动，
> 暂存区为空；剩下的都是他人 in-progress（D6 清单见下，主要是 `auth.py` / `users.py` /
> `frontend/student/**` / `docker-compose.yml`）。
> ⚠️ **注意：并行会话既会"提交"也会"只改不提交"** —— 历史里能看到他人的 `b582cef`（student 端），
> 而 2026-09-30 我接手时有**半个需求的实现躺在工作区里没提交**（计划 §34.1 / 坑 35）。
> **接手任何需求前先 `git status` + 读一遍 diff**，别默认工作区是干净的。
> ⚠️ **P8 之后 `docker-compose.yml` 是个特例**：**提交版**只含"删 uploads 卷"那两处，
> 而**工作区版**还带着他人未提交的两处（nginx conf.d 挂载收窄 + backend `user: "root"`）。
> 所以别人再 `git add docker-compose.yml` 时会把那两处一起带走 —— 见坑 38。
>
> ⚠️ **2026-09-27 数据清空**：`job_profiles` / `job_raw_data` / `data_import_jobs` / `companies` /
> `job_company_links` / `chat_sessions` / `chat_messages` 全为 **0**，`users` 只剩 `s7admin`，
> `uploads/` 与 `output/` 已无任何文件 —— **干净的空白起点**。
> 备份（本地文件、**不在 git 里**）：`backups/jobdata-20260927/`
> （`jobdata.sql` 243KB 三表 / `chat.sql` / `report-4eb1ff15.docx` / `import-uploads/` 5 个 xlsx / `extras/`）。

### ❌ 绝对不要 stage（他人 in-progress，D6 不动清单）

`backend/app/api/v1/auth.py`、`backend/app/api/v1/users.py`、`docker-compose.yml`、
`frontend/student/**`（多个 `D` + `??`）、`frontend/admin/tsconfig.tsbuildinfo`、`backups/`、
`backend/tests/test_api/__init__.py`、`backend/scripts/smoke_p0_p1.py`、
`frontend/admin/preview/*`、`frontend/layout-previews/*`、`docs/archive/*`、`项目开发文档.md`。

---

## 四、更早的 7 个 commit（上一次会话，新→旧）

| commit | 内容 |
|---|---|
| `0ef35ba` | **任务 1**：岗位↔公司多对多 DDL（`companies.scale/region`、`job_company_links.region/city/salary/source_url`，只加不删） |
| `a897f44` | **P4b**：岗位信息/岗位画像**分离** + 重跑 portrait（含修掉"模型换键名 → 静默落默认值"） |
| `4d5a190` | **P4a**：职业字段确定性回填（岗位晋升/换岗方向/所需证书）+ 查清 portrait 静默失败 |
| `d07df3d` | **C1（P3）**：`viz` SSE 事件 + `chat_messages.viz` + L1 路由（命中即 0-token 工作流） |
| `193b490` | 管理端**删除岗位必 500** 修复（清 embedding 子行 + 追平 `job_count`） |
| `7b8d959` | **P2**：岗位去重粒度改 `(岗位名, 公司)` ← **已被任务 2/3 改回"只按岗位名"**（任务 3 已删掉公司维度那列） |
| `11db841` | 真实画像 JSONB 多形状导致「岗位管理」500 + P1b 数据卫生清理脚本 |

---

## 五、库 / 环境现状（**2026-09-30 复核：已回到空的空白起点**）

> ✅ **本轮结束时库是空的**（`p/r/c/l/j/k/t/cs/cm` 全 0、`users=1`、`llm_routes` 三键在位）。
> **没有任何待清理的现场** —— 上一轮留的那两条演示工单（#1411/#1412）已随 §34 一起清掉。
> ⚠️ **2026-09-30 起 `job_raw_data` 里也不会再出现不合格岗位**：质检 D 级行不落库（计划 §34）。

> ⚠️ **库卫生教训（连续两轮都踩到，务必照做）**：`cleanup_test_data.py --apply`
> **清不掉"不匹配测试模式"的东西** —— `--keep` 的验收任务、自取文件名的工单
> （`acclink_*.csv`、`b33_demo.csv`…）、验收脚本注册的临时管理员，以及
> `link_fetch_cache` / `link_xpath_templates` 里那次抓取/学习留下的行。
> **库复原 = 先跑那个脚本，再逐条核对后精确删除**，最后逐表 `psql` 复核到全 0。

- **库的常态：全空起步** —— `job_profiles` / `job_raw_data` / `data_import_jobs` / `companies` /
  `job_company_links` / `link_fetch_cache` / `link_xpath_templates` / `chat_sessions` /
  `chat_messages` 全为 **0**，`users` **1**（`s7admin`）。
  另外 `test_api` 自己也会往库里塞数据（`test_admin_jobs` 建完不清理），且**跑测试必须在清理之前**（坑 3）。
- **`companies` / `job_company_links` = 0**（用户的含公司表**还没给**）→ B3-1/B3-2 的真实验收
  用的是**公开真实岗位链接**（Lever demo 板）与**结构化的中文岗位页夹具**，不是用户数据。
- **DDL**：`apply_ddl.py` **35 步**（8 表 + 14 列 + 0 外键 + 9 索引 + **4 删除**），幂等；
  **B3-1/B3-2 都是零 DDL 改动** —— `link_fetch_cache` / `link_xpath_templates` 两表**批 2 就已建好**
  （`apply_ddl.py:205-237`），`job_profiles.source_url` / `enrich_stats` 也早已 ADD COLUMN
  （`:260-269`）；两轮只是**补上缺失的 ORM 映射**。
- **`job_profiles` 唯一键** = **`uq_job_profiles_title_key (title_key)`**（任务 3 起单键）；
  `company_id` 列与其 FK/索引**已删除** → 岗位↔公司只在 `job_company_links`。
- **路由绑定**：`job_quality → longcat:LongCat-2.0`、`job_portrait → deepseek:deepseek-flash`、
  `default → longcat:LongCat-2.0`；**新增的 `job_link_extract` 故意保持"未绑定"**
  （不绑就回落 `default`，功能等价 —— 绑哪个模型是你的配置决定，管理端「功能路由」页可直接绑）。
- **后端镜像**：B3-1 时**重建过**（`Dockerfile.backend` 新增 `trafilatura` 并显式钉住 `lxml`）。
- **两个链接富化开关，默认都是关**：`LINK_ENRICH_ENABLED`（总开关）、
  `LINK_ENRICH_LLM_ENABLED`（只关 L3 LLM 层）。⚠️ 验收脚本用的是**进程级 env**
  （`docker exec -e ...`），所以**不需要改 .env、也不需要重启容器**就能复现。
- **管理端前端**：**两轮都无需改动** —— 导入详情弹窗的「stats JSON」页签会渲染整个 `stats`
  对象（`Import.vue:364-373`），链接富化的统计直接可见；`job_link_extract` 也会自动出现在
  「功能路由」页（该页由后端 `FUNCTION_KEYS` 驱动）。
- **登录**：管理端 `http://localhost/admin/`，学生端 `http://localhost/`，
  账号 `s7admin` / `S7admin12345`（学生端也能用同一账号 —— 学生端登录不校验 role）。

---

## 六、下一步：任务 4 / 5（范围已与用户对齐，详见计划 §22.5）

**任务 3 —— 切换单键 + 删列** ✅ **已提交 `c0becc5`**（完整交付记录见计划 §23）
1. ✅ `apply_ddl.py` 补上**删列/删索引/删外键**能力（幂等 `IF EXISTS`；自检口径含"已删除"）；
2. ✅ 删 `job_profiles.company_id` + FK `fk_job_profiles_company_id` + `ix_job_profiles_company_id`；
3. ✅ 唯一索引换成 **`uq_job_profiles_title_key (title_key)`**；
4. ✅ 清掉 ORM/schema/白名单/注释里对 `company_id` 的残留引用；
5. ✅ **验收**：那个"删公司撞唯一索引 → 500"的隐患**从结构上消失**（列已不在，路径不存在）。

**任务 4 —— 接口 + 管理端** ✅ **已提交 `54996a3`**（完整记录见计划 §24）
- 公司侧 `scale`/`region` 已接到接口、列表/详情/修正弹窗（**没有"新建公司"**，公司是导入副产品）；
- 岗位详情「在招公司」已接上 `region`/`scale`/`salary`/`source_url`（`is_primary` 文案改「最早」）；
- **省 → 市级联筛选**：岗位页按招聘所在地、公司页按公司所在地，单选可清空；
- 口径统一为 `coalesce(关联行地域, 公司地域)`（筛选 / 级联选项 / 详情展示三处同源）；
- 管理端前端已**重新构建并刷进命名卷**（§19.7）→ 现线上 `/admin/` 就是任务 4 的版本。

**任务 4 续 —— 级联选项改用官方行政区划参考数据** ✅ **已提交 `dc94057`**（计划 §25）
- 用户追加要求：「参考 <http://xzqh.mca.gov.cn>，选择省、市，**只做到省市**」；
- 新增 `backend/app/core/geo_divisions.py`（**34 省级 / 384 第二级**，含港澳台；
  直辖市第二级=自身）+ 生成脚本 `backend/scripts/build_geo_divisions.py`（可重跑/`--check`）；
- 下拉 = **官方参考数据 ∪ 库里的值**；新增 `normalise_geo_name()` 在**所有写库路径**上
  把省/市收敛成**短名**（导入「广东省」→ 库里「广东」），保证"下拉给的值 == 库里的值"；
- 省级短名**写死**（规则版会把「内蒙古自治区」剥成「内」，已修 + 已钉测试）；
- 前端**无需改动**（选项由后端给），所以没有重新部署。

**任务 5 —— 验收与收尾** ✅ **已提交 `052b6ba`**（计划 §26）
- 新增真栈验收脚本 `backend/scripts/acceptance_multimany_geo.py`：
  **容器内经真实 HTTP**（`localhost:8001`）跑 **14 项**，含**删公司 204**、**删岗位 204**、
  地域筛选、写法同源、级联选项；**14/14 通过**；
- 全量回归与基线逐项一致；复跑 `cleanup_test_data.py --apply`。

**P4 / C2 零成本只读工具** ✅ **已提交 `0e70444`**（计划 §27）
- 新增 `job_search` / `job_detail`（`core/agent/tools/jobs.py`）与 `user_snapshot`
  （`core/agent/tools/snapshot.py`），全走 DB、**0 LLM 调用**，已注册进 `AGENT_TOOLS`；
- **抽共享服务** `domain/services/job_query_service.py`：管理端岗位列表与 `job_search`
  共用同一套筛选语义（含 `coalesce(关联行地域, 公司地域)`），`admin/jobs.py` 已重构为调用它；
- **🔒 隐私硬化**：`_inject_runtime_args` 由"模型没给才注入"改成"**运行时身份强制覆盖**"
  —— 否则学生可以用 `user_snapshot` 读**别人**的画像。测试钉到节点级端到端；
- 32 例新测试；`test_core` 3 failed（仍是既有 env）/ 603 passed、`test_api` 0 failed → **0 新增失败**；
- ⚠️ 空库下行之无效（无岗位可查）—— 真栈演示要等含公司/地域的新数据。

**P6 第一步 —— B3-1 Link Enrich v1 + C4 `link_fetch`** ✅ **已提交 `e0d1508`**（计划 §30）
- **零 LLM** 的链接富化：`core/link_enrich/`（`urls` L0 发现 / `safety` SSRF 守卫 /
  `fetch` 逐跳复检抓取+缓存 / `extract` JSON-LD→og→正文 / `merge` 确定性合并 / `service` 编排）；
- **插入点 = `dedup` 之后、`quality_judge` 之前**（用户裁决 A）：质检按"信息完整性/描述质量/
  薪资"判 D，若链接里明明有这些却因表格没写被判 D 丢掉，富化就白做了；
- **SSRF 守卫**（本批最重要的安全件）：导入表是用户上传的任意内容、抓取由服务器发起。
  实测拦下 `http://169.254.169.254/latest/meta-data/`；`url_safety.py` **不是**守卫
  （未知域名明确放行），所以另写。**已知残余风险：DNS rebinding（TOCTOU），没做 IP 钉扎**，
  已在 `safety.py` 注释里写明「若将来对外开放导入必须先补」；
- **零 DDL 改动**：`link_fetch_cache` / `job_profiles.source_url`/`enrich_stats` **批 2 就已建好**，
  本轮只补**缺失的 ORM 映射**（此前这些列在库里但没人能读写）；
- 统计落 `data_import_jobs.stats.link_enrich`（开关关着也写 `enabled=false`，自解释）；
  **管理端无需改动即可看到** —— 导入详情弹窗的「stats JSON」页签渲染整个 `stats`；
- 依赖变化：`Dockerfile.backend` 加 `trafilatura` + **显式钉 `lxml`**（此前只是传递依赖），
  **后端镜像已重建**；
- 151 例新单测（网络全用 `httpx.MockTransport`）；真机验收 `backend/scripts/acceptance_link_enrich.py`
  （真实 HTTP：上传→处理→轮询→校验 stats 与库，含 SSRF 靶子与"同文件导入两次命中缓存"）**19/19 通过**；
- ⚠️ 本轮**验收自己抓出并修掉了 3 个真缺陷**（详见计划 §30.11）：`city` 被清洗占位值「未知」
  挡掉导致链接里的真实城市永远补不进、`from_cache` 字段被同名 classmethod 覆盖、
  有界读取只 break 不裁剪。

**P6 第二步 —— B3-2：L2 XPath 模板 + L3 LLM 精简提取** ✅ **已提交 `86c2bc8`**（计划 §31）
- 机制：**模型只在"每个域第一次"被调用一次**（L3），产出可复用定位式落
  `link_xpath_templates`；同域后续页面走 **L2 模板命中 —— 零调用**。实测：第一页
  1 次调用/1644 token 学 6 个字段，第二页 `llm_calls=0` 且取到的是**第二页自己的值**；
- **两条"不信任模型"的硬约束**（与"不编造数据"的接合点）：① 只接受**候选菜单内**的
  XPath，模型自己编的一律丢弃；② 值以"该 XPath 在本页**重新取到**的文本"为准，
  **不信模型抄写的值**（抄错/编造都会在重新取值时暴露）；
- **候选生成**（本地规则，零 LLM）：只产 id/class/name 型**语义锚点**，绝不产绝对路径
  （同站第二页必失效）。含关键的**「标签-值」配对定位式**：
  `//li[contains(., '薪资')]/span[…'p-value']` —— 因为 `p-value` 这类 class 在整页
  匹配 5 个元素，只按 class 定位会**静默取错值**；配对式**只保留验证过唯一的**；
- **安全**：模型产出的 XPath 执行前过**白名单**（禁轴/联合/`document()`/`@*`、
  限长度与谓词数、禁 `//*[contains(., …)]` 全节点子串匹配）。XPath 不能执行代码，
  风险是 DoS 不是 RCE，配套还有文档大小上限（2MB）；
- **新开关**：`LINK_ENRICH_LLM_ENABLED`（默认关）+ `LINK_ENRICH_MAX_LLM_CALLS`(10) /
  `LINK_ENRICH_MAX_TOKENS`(50000)；**0 = 不限制**，要关 LLM 层请用开关。超限只停后续调用、
  **保留规则结果**。L2 **不受** LLM 开关约束（复用已学模板是零成本的）；
- 功能键 `job_link_extract`（计划作者早已预留，此前 `wired=False`）→ 本步置 `wired=True`；
  **管理端无需改动**（路由页由后端 `FUNCTION_KEYS` 驱动）；
- 顺带补上**全仓第一个 token 计量** `core/llm/usage.py`（`usage_metadata` 一直有数据、
  只是没人读；`reports.tokens_used` 等列此前恒为 0）；
- 91 例新单测；真栈验收（**真实模型**）`scripts/acceptance_link_enrich_llm.py` **8/8**。

**后续（用户尚未指派）**：**L4 冲突裁决**（用户裁决本批不做 —— 它是唯一会让模型改掉表格已有值的
环节，且目前无真实冲突样本）、**B3-3**（导入页 enrich 统计专门展示）、**P7**（知识库/嵌入 key、
工具调用与 token 统计）、**P8**（卫生项）；以及 §22.6 剩余裁决 —— ② 是否做两表结构分离
（新表 `job_portraits`）④ 级联下拉要不要"只列有数据的省"。
⚠️ `companies` / `job_company_links` 仍是 0 行 → 级联下拉列得出全部省市，但**选了会得到空结果**。

**前端图表的真机验证怎么做**（pytest 抓不到"静默不渲染"）：本轮用 Tabbit 浏览器
（`tabbit` 技能）打开 `http://localhost/admin/chat` → 该条消息点「查看」→「预览」，
然后：① 看 **canvas 是否创建**；② 抓 **console 是否有 `series.radar not exists`**；
③ 因为模型可能读不了图，改用 **canvas 像素计数**证明序列色真的画出来了
（本轮 `#409eff` 9,562 px / `#67c23a` 9,856 px）。造验证数据前记得 `viz` 要放**数组**里。

> **2026-09-29（B3-3）补充**：Tabbit 安装包下载 **403**，于是改用 **本机 Chrome + CDP +
> 隔离 `--user-data-dir`**（Node 24 自带 `WebSocket`，不需要 Playwright），并用
> **DOM 文本 + 元素几何（`getBoundingClientRect` 面积）+ 计算样式**代替像素计数 ——
> 比像素更能直接证明"分区真的渲染出来了、且不是 `display:none`"。详见 **坑 28**。

**六维口径（P5 第一步已落地，见计划 §28）**：
- **维度定义唯一来源**：`backend/app/core/dimensions/rubrics.py`（`DIMENSIONS` / `DIMENSION_ORDER`）；
  `resume_agent.schemas` 只是它的 re-export；
- **两套评分标准**（同名不同尺，都在同一个文件里，**改数据即迭代**）：
  `RUBRICS["candidate"]`（评"这个人有多强"）/ `RUBRICS["job"]`（评"这个岗位要求多高"）；
  改完升 `RUBRIC_VERSION`（入库应记版本，便于追溯"这批数据按哪版打的"）；
- 两份提示词都由 `render_rubric(side)` 渲染 → **别再往提示词里写死评分标准**；
- 岗位画像的维度块顶层键现在叫 **`six_dimensions`**（落 `job_profiles.requirement_intensity`），
  六维中文键，`key_skills` 只挂「专业技术能力」；`portrait_builder` 保留旧口径别名作第二道防线。

**工具也能产图了（P5 第二步，见计划 §29）**：
- 工具返回 `{"...业务数据...": ..., "viz": [...]}` → `core/agent/nodes.py::_split_tool_viz`
  把 `viz` **摘出来**（业务数据进 `ToolMessage` 给模型；viz 进
  `config["configurable"]["viz_sink"]` **只给前端**）→ `api/v1/chat.py` 跑完 agent 后与 L1 工作流
  **同一套** SSE 下发 + `chat_messages.viz` 落库；
- ⚠️ **viz 绝不能进 `ToolMessage`**：那是 ECharts option（几十上百个数字/中文键），纯烧 token；
- `gap_analysis`（我 vs 一个岗位，两序列雷达 + 逐维 `gap = 岗位要求 − 我的`）/
  `job_compare`（多岗位要求强度对比），都是 **0 LLM**；任一侧缺六维就 `comparable=False`
  **不出图**，缺维传 `None` 不用 0 顶替；
- **`chat_messages.viz` 是 JSONB 数组**（一条消息可以多张图）—— 手动造数据验证时别插成裸对象，
  否则管理端接口会 500（pydantic `list_type` 校验，实测过）。

---

## 七、待用户裁决（跨任务）

1. 画像提示词里删掉「晋升路径 / 转岗方向」（按定义它们属**岗位信息**，现在模型产了但不写库 = 白费 token）；
2. 是否做**两表结构分离**（新表 `job_portraits`，可版本化 / 记模型与置信度）；
3. 是否绑定 `default` 路由（**当前已绑到 longcat，能跑**）；
4. 任务 4 的筛选交互细节（级联下拉要不要"全部/不限"、是否多选）；
5. **`processing` 任务无启动对账**（B3-1 发现，未修）：服务重启/`--reload` 杀掉后台任务后，
   该任务行**永远显示"处理中"**，没有任何机制把它标成 failed。修法 = 启动时把残留
   `processing` 标 failed（附"服务重启中断"）。属独立小项，是否纳入下一批由用户定；
6. `link_fetch` 工具目前**没有调用频率限制**（模型可连续调用去压某个站），与 `web_search`
   同类性质；要不要加闸门由用户定；
7. ~~**地域短名规则在"区级"名字上结果奇怪**~~ → ✅ **已裁决并落地 `318aa04`**（2026-09-29，
   计划 §33）：改成 `kind` 感知，区级/链式收敛到正确**级别**。原文如下（存档）：
   `normalise_geo_name` 只剥**最后一个**行政后缀 → `杭州市余杭区` → `杭州市余杭`、
   `深圳市南山区` → `深圳市南山`。这种值既不是市也不是区，**按市筛选匹配不上**。
8. ~~**候选 XPath 生成偏中文**~~ → ✅ **已裁决并落地 `318aa04`**：改成 **ASCII 词元匹配**。
   ⚠️ 本条**原文的诊断是错的** —— 英文关键词本来就有、页面也没有那些标签，
   真病是短英文词按子串误命中，见 §33.5 / 坑 34。原文如下（存档）：英文站命中少
   （真实 Lever 页只有 6 个候选，且模型选到了"次要地点"元素）。要不要补英文标签模式
   （`Salary`/`Location`/`Experience`）由用户定。
9. **（新增）裸区名歧义**：`朝阳区` 无法判断所属市 —— 参考数据只到省市两级
   （用户 2026-09-27 要求），根治要引入第三级数据，**与那条要求冲突**，需用户先拍板。
10. **（新增）`db_writer` 工具没有质量闸门**：`core/job_agent/tools/db_writer.py` 能
    **直接**往 `job_raw_data` 写行，也能把 `is_active` 显式设成 `False`。它本身不做质检，
    所以"不合格"在那里无从判断 —— 要不要给它加闸门（或干脆禁止它写 raw）由用户定。
11. **（新增，P8 带出来的）上传落盘依赖 `./backend` 这个 bind mount**：代码写的是相对 CWD 的
    `uploads/import`（= 容器里 `/app/backend/uploads/import`），而 P8 又把"本为它准备"的
    `uploads` 命名卷删掉了。⇒ 在**没有**该 bind mount 的部署（如生产镜像直接跑）里，
    上传会落到容器可写层 → **重建即丢**。两条路：① 给上传单独挂一个持久卷；
    ② 让代码改写 `/app/uploads`（那个卷本是为它建的）—— 后者是**改数据落盘契约**，
    会牵动 `UPLOAD_DIR`、`cleanup_test_data.py` 的 `--uploads-dir` 与两个验收脚本。**由用户定**。

---

## 八、环境坑（本会话踩过，别重复）

1. **`test_api` 会把 `job_portrait` 与 `default` 都解绑**（`test_admin_llm_config.py` bind→unbind，
   测试连 dev 库）。**2026-09-27 实测**：跑完全量回归后 `llm_routes` 只剩
   `job_portrait` + `job_quality`，**`default` 那行被删掉了**（此前只记了 `job_portrait`，
   漏了 `default` —— 而 `default` 是 `job_extract`/`resume_parse` 等的前置，必须补回）。
   ⇒ 跑完测试**两个都要重绑**：
   `PUT /api/v1/admin/system/routes/job_portrait` 体 `{"model_id": 26}`；
   `PUT /api/v1/admin/system/routes/default` 体 `{"model_id": 215}`（longcat:LongCat-2.0）。
   本会话的做法：`Invoke-RestMethod` 打 `http://localhost/api/v1/admin/auth/login`
   （`s7admin`/`S7admin12345`）换 token，再 PUT —— **别直接写 `llm_routes` 表**：
   接口里的 `_touch_llm_registry()` 才会让后端**热重载内存快照**，直写 SQL 不生效。
2. **宿主跑不了 import `app.*` 的脚本**（`.env` 含 docker 专用键 → pydantic `extra_forbidden`）→
   一律 `docker exec -e PYTHONPATH=/app/backend -e PYTHONIOENCODING=utf-8 -w /app/backend career_backend python …`；
   只有**不 import app** 的脚本（如 `cleanup_test_data.py`）才能在宿主跑；
3. **跑测试与"库干净"互相冲突**：顺序是"先跑测试拿证据 → 再 `cleanup_test_data.py --apply`"；
4. 控制台中文乱码 / PowerShell 吞 JSON 引号 / `Select-Object -First N` 断管致 exit 1
   → 都是**显示假象**；JSON 用文件传（`--data-binary "@file"`），真值用 `psql` 核对；
5. 前端命名卷 `admin_frontend_dist` **只在卷为空时**才从镜像播种（计划 §19.7）；
6. **`cleanup_test_data.py --apply` 末尾必然 `UnicodeEncodeError` 退出码 1**（GBK 控制台编不出它
   summary 里的一个 `⚠`）。**删除发生在报错之前**，退出码 1 不代表没删干净 → 用 `psql` 逐表复核；
7. **加过 `DROP` 的对象必须同时从创建清单里删干净**（任务 3 实测踩到）：`ix_job_profiles_company_id`
   忘了从 `INDEX_SPECS` 摘掉，删完列后 `CREATE INDEX ... (company_id)` 立刻 `UndefinedColumnError`。
   脚本是**单事务**，整批回滚、库毫发无损（`\d` 复核过），补掉重跑即通过；
8. **`ruff` 全仓有历史告警，全在学生端进行中的文件**（`domain/models/profile_snapshot.py`、
   `student_profile.py`、`tests/test_domain_services.py` 等）—— 与任务无关，别顺手"修好"它们（D6）。
   **2026-09-29 实测是 83 条 / 39 个文件**（本节旧文写 76 —— 差额来自他人 in-progress 的改动，
   与本批无关）。本批改动的 11 个文件 `ruff check` **全部通过**。
   ⇒ 判定"我有没有引入告警"要**对着自己改的文件跑**，别拿全仓数字比。
9. **改完管理端前端要刷命名卷**（§19.7）：`docker compose up -d --build admin-frontend`
   **不刷新** `studentjobagent_admin_frontend_dist`（Docker 只在卷为空时播种）。本次的做法是
   `rm -rf /dest/*` 后把宿主 `frontend/admin/dist` 拷进卷；**验证要看抓包结果，不是文件拷没拷**：
   请求**已删除**的旧 bundle，nginx 的 SPA fallback 会返回 **200 + index.html**
   （`Content-Type: text/html`）→ 不能当"没刷干净"的证据；
10. **`Invoke-WebRequest` 的 `.Content` 是 Latin-1 解码**，用它查中文标记会**全部 MISS**
    （ASCII 标记如 `geo-options` 正常）。要看中文得按 UTF-8 解 `RawContentStream`
    —— 否则会误判"前端没部署上"；
11. **别对同一个带连接池的 engine 反复 `asyncio.run()`**（任务 5 实测踩到）：脚本里把
    seed / 查库 / 清理各写成一个 `asyncio.run(...)` → 每次都新建事件循环，而
    `async_session_factory` 背后是**带池**的模块级 engine（连接绑在第一个 loop 上）
    → 第二个 `asyncio.run` 立刻抛 `Future attached to a different loop` / `Event loop is closed`。
    **pytest 里不会暴露**，因为 `conftest` 的 `test_session_factory` 用的是 **NullPool**。
    要写独立脚本：seed / 查库 / 清理**全放同一个 loop**（HTTP 用同步 urllib 直接调即可）；
12. **`docker exec … | Select-String` 会让退出码看起来是 1**（脚本其实是 0）：
    要判定脚本退出码，先落变量 —— `$out = docker exec …; $LASTEXITCODE` —— 再过滤输出，
    否则会把"显示假象"当成"验收失败"；
13. **⚠️ 绝对不要用 PowerShell 改源码文件**（2026-09-27 实测把测试文件毁了一次）：
    `Get-Content -Raw` + `-replace` + `Set-Content -Encoding UTF8` 在 PS 5.1 下会把 UTF-8
    **按 GBK 重解再写成 UTF-8**（中文全变乱码）**并加 BOM**，还会因为 `-NoNewline` 等细节
    折叠换行 → 文件直接语法错误（ruff 报 159 条）。改文件只用 `edit` / `write` 工具；
    PowerShell 只用来**跑命令**。
    （B3-1 又踩了一次：为了改一个方法名用了 `-replace`+`Set-Content`，**BOM 被加上**、
    幸好换行未动；用 .NET `ReadAllText`/`WriteAllText(UTF8Encoding($false))` 去掉了 BOM。
    **结论不变：改文件只用 `edit`/`write`。**）
14. **⚠️ 跑真栈验收时不能改后端任何 `.py`**（B3-1 实测踩到）：uvicorn `--reload` 监听
    `/app/backend` **整个目录**（含 `scripts/`、`tests/`），一改就 reload，
    **正在跑的后台导入任务会被杀掉**，而任务行**永远停在 `processing`**（见 §七.5）。
    同理验收期间尽量别跑 pytest（会写 `.pytest_cache`）。要边等边干活就改仓库根的
    `docs/`（未挂进容器）。
15. **别让两次导入并发跑**（B3-1 实测踩到）：两次导入的 LLM 阶段并发会让质检调用
    受限流/超时，而 `quality_judge` **任何异常都返回 D 级**（`_DEFAULT_QUALITY`）
    → 该行不生成画像 → 落库断言**假红**。验收脚本里一律**串行**：等第一次跑完再起第二次。
16. **`pytest.ini` 的 `asyncio_default_fixture_loop_scope=session` 是个陷阱**（B3-1 实测踩到）：
    **异步夹具跑在 session 循环、测试体跑在 function 循环**，而应用引擎是**池化**的
    （`pool_size=20`）→ 夹具里一碰连接就把连接绑死在 session 循环，测试体再用必报
    `got Future attached to a different loop`（`db_session` 夹具就是这样；只在**夹具内**
    用连接才会中招，在测试体内用通常没事 —— 所以它表现为"偶发/顺序相关"）。
    要写库的测试用**"sync 测试 + 单个 `asyncio.run` + `test_session_factory`（NullPool）"**，
    与 `test_job_dimension_scores.py` 同一约定。
17. **`lxml.html.HTMLParser` 不接受 `resolve_entities`**（那是 `XMLParser` 的选项）——
    传了直接 `TypeError`，而且会让**每个页面**都返回"解析失败"；真正要的是 `no_network=True`。
18. **lxml 解码：`str` 正确、`bytes` 无声明时按 Latin-1 解**（中文全成 `é«çº§`）。
    `bytes` + 文档内 `<meta charset>` 才按声明解（GBK 站靠这条）→ 见
    `link_enrich/extract.py::_to_parseable`。
19. **`job_profiles` 没有 `description` / `city` / `region` 列**：描述在 `job_raw_data`，
    招聘所在地与招聘薪资在 `job_company_links`（岗位是**角色级**、不含地域）。
    写验收 SQL 时按直觉查这些列会 `UndefinedColumnError`（B3-1 连踩两次）。
20. **自己生成的表达式必须过得了自己的校验器**（B3-2 自查抓到，**静默失效**的典型）：
    XPath 字符白名单一开始漏了**逗号**，而主力形状
    `concat(" ", normalize-space(@class), " ")` 需要逗号 → 所有候选都被自己的校验器
    拒掉，表现为"**候选永远为空**"却**不报错**。加新规则时务必配一条
    "本模块生成的表达式必须通过本模块校验"的用例（`test_link_enrich_xpath.py` 已有）。
21. **同一种 class 在多行重复时，按 class 定位 = 取第一个匹配 → 静默错数据**
    （中文岗位页「标签-值」结构的标准形态）。要生成"按标签文字锚定那一行"的配对
    定位式（`//li[contains(., '薪资')]/span[…'p-value']`），并且**只保留验证过唯一的**。
    另外：`contains(.)` 的性能陷阱**只对 `//*` 成立**，`//li[contains(., …)]` 是正常用法 ——
    别一刀切禁掉（禁了会连自己的配对定位式一起拒掉）。
22. **加 LLM 功能键前先 grep `FUNCTION_KEYS`**：计划作者可能已经预留了键
    （`job_link_extract` 就是这样，此前 `wired=False`），别另起一个新键名。
    管理端「功能路由」页由该常量驱动 → **加键/改 wired 不需要改前端**。
23. **token 计量只有 `usage_metadata`**：本仓的 longcat/deepseek 适配器**不回**
    `response_metadata["token_usage"]`（实测是缺的），要从 `message.usage_metadata`
    读（见 `core/llm/usage.py`）。另外用量缺失时**调用次数照记**，否则"供应商不回报
    用量"就绕过了调用数闸门。
24. **脚本进程里的网关快照是空的**：`get_llm_gateway()` 的 DB 路由快照由 app 启动时的
    `reload_registry` 装载 —— 裸 `python scripts/xxx.py` 不会有它，于是**回落 env 配置**
    （`LINK_FALLBACK_ORDER=deepseek,qwen`，默认 `deepseek`）。实测**能正常调用**，
    但"脚本里测出的路由行为"与"服务进程里的"不一定相同，写断言时注意。
25. **⚠️ §五 那句"验收脚本用进程级 env 就够、不用改 .env 不用重启"对 HTTP 形态的脚本不成立**
    （B3-3 实测，**这条请以本节为准**）：`acceptance_link_enrich.py` 走的是**真实 HTTP**，
    脚本里的 `get_settings()` 只是**脚本自己的守卫** —— 加 `-e LINK_ENRICH_ENABLED=true`
    能让守卫通过，**但真正干活的富化跑在后端进程里，后端开关仍是关的**，落库会得到
    `stats.link_enrich = {enabled:false}`（然后富化相关断言全红）。
    要跑真实富化**必须让后端进程带开关**；做法见坑 26。
    （`acceptance_link_enrich_llm.py` 是**进程内**直调 `enrich_rows`，所以对它是成立的 ——
    两条命令的差别就在这。）
26. **容器内起"临时第二后端"的正确姿势**（B3-3 实测）：为了不改 `.env` / 不动
    `docker-compose.yml` / 不重启主后端，用**受管后台作业**跑：
    ```powershell
    docker exec -e LINK_ENRICH_ENABLED=true -e LINK_ENRICH_LLM_ENABLED=true `
      -e PYTHONIOENCODING=utf-8 -w /app/backend career_backend `
      python -m uvicorn app.main:app --host 0.0.0.0 --port 8002
    ```
    **`docker exec -d … sh -c "… nohup … &"` 起不来** —— `-d` 的会话一结束就把子进程带走
    （实测 `/tmp/xxx.log` 都不生成）。收尾时**按 cmdline 精确定位 PID 再 kill**
    （容器里没有 `ps`，用 `/proc/*/cmdline` 扫），别误杀主后端
    （主后端是 `--port 8001 --reload`）。
27. **写"抓到页但 0 字段"的用例时，`<body>` 里一个字的正文都不能有**（B3-3 实测踩到）：
    text 层只要取到任何正文就会塞 `description`，而 `description` 是**可填**字段 →
    用例立刻失去意义（`<p>x</p>` 就让 `rows_fields_filled` 从 0 变 1）。
    要的是"只有 `og:title`、正文为空"—— 因为 `title` **刻意不可填**（`merge.py:25`）。
28. **Tabbit 装不上时的替代**（B3-3 实测）：Tabbit 安装包下载 **HTTP 403**（重试两次都不行）。
    可行的替代是**本机 Chrome/Edge + CDP + 隔离 `--user-data-dir`**（Node 24 自带 `WebSocket`，
    **不需要 Playwright**），只访问 localhost，不碰用户真实浏览器配置。
    ⚠️ 并且**模型可能读不了图**（`deepseek-v4-flash` 无图像输入）→ 别把"看截图"当证据，
    改用 **DOM 文本（`innerText`）+ 元素几何（`getBoundingClientRect` 面积）+ 计算样式**，
    这比像素计数更能直接证明"分区真渲染出来了、且不是 `display:none`"（§六 的思路同源）。
29. **这个环境的 PowerShell 没有 `Invoke-RestMethod -Form`**（PS 5.1 语义）→ 多部件上传
    别在 PowerShell 里拼，改用**容器内 Python + httpx**（`docker exec -i … python -` 从 stdin 读代码，
    顺带绕开 PowerShell 的引号地狱）。
30. **⚠️ "城市短名 == 省短名"会让"按级别判断"翻车**（§31.11 ① 自查抓到）：
    `海南藏族自治州`（青海）`_shorten` 后是 `海南`，而 `海南` **同时是省短名** ——
    第一版实现用"短名在不在省集合里"判断，于是把青海的州判成了海南省。
    正确判据是"**输入本身**是不是省级写法"（`text in PROVINCE_ALIASES`）。
    ⇒ 与坑 20 同源：**同名不同级**时"结果长得对"不代表"判断依据对"。
31. **`geo_divisions.py` 是生成物**（文件头写着"别手改"）：往里加派生表**必须同时改
    `backend/scripts/build_geo_divisions.py` 的模板**，否则下次重跑就丢（§31.11 加了
    `PROVINCE_ALIASES` / `CITY_ALIASES` / `CITY_SHORT`，两处都改了）。
    `--check` 需要外网；只改模板不改数据时**不必重跑**生成器。
32. **`apply_ddl.py` 不能从零建库**（§31.11 实测）：它只做"加表/加列/加索引/删列"的**补丁**，
    在**空库**上会 `UndefinedTableError: relation "profile_snapshots" does not exist`。
    ⇒ 想"另建一个干净库跑回归"这条捷径走不通（除非先跑 alembic），只能清空现库。
33. **⚠️ "在干净库上对账"必须真做，不能只看数字涨没涨**（§31.11 实测）：
    本轮第一次回归跑出 **6 failed**（基线 3）——多出来的 3 个**全部**由当时为演示 UI 灌的
    一行 `Sales Engineer AH` 引起：`test_career_fields::TestBackfilledData`（2 条）与
    `test_chat_workflows::TestClassifyTitle` 断言的是"**库里所有**岗位画像/标题"，
    库里有一条不合口径的数据就红。**清库复跑即回到 3 failed**。
    ⇒ 结论：跑回归**前**先清库（坑 3 那条纪律的加强版）；库里留了演示/验收数据时，
    别把多出来的 failed 当成退化。
34. **交接文档里的"判断"也要先实测**（§31.11 ②）：原文把 ② 写成"候选生成偏中文、
    要补英文标签模式"，实测发现**英文关键词本来就有、页面也没有那些标签**，
    真病是短英文词按子串误命中（`org` ⊂ `Georgia`）。照原文做会**白做且引入更多假阳性**。
    ⇒ 报告里的结论性描述（尤其"要不要做 X"这类）在动手前值得先花十分钟量一下。
35. **⚠️ 并行会话会把实现"只改不提交"地留在工作区**（2026-09-30 实测）：接手
    "原始数据里不存不合格岗位"时，`git status` 显示 `import_pipeline.py` /
    `job_persist_service.py` / `test_company_service.py` / `Import.vue` 已是 modified ——
    **另一个会话当天已经把这一半做完了，只是没 commit**。
    ⇒ **接手任何需求前先 `git status` + 读一遍 diff**；若已有人做过，正确做法是
    "读 diff → 跑测试确认可用 → 补它没覆盖的部分 → **明确告知用户**"，
    而不是重写（会冲突/重复），也不是默认工作区干净（会做重）。
36. **改行为时，要 `grep` 的不只是代码，还有"断言与注释"**（2026-09-30 实测）：
    `acceptance_link_enrich.py` 里 `c.check("富化后的行已落原始表", raw is not None)`
    连同它的注释"**无论判 D 与否都会写入**"都在**编码旧规则** —— 行为一改，这条会**假红**，
    注释还会误导后人。⇒ 行为变更后 `grep` 一遍相关关键词（含 `docs/`），逐条判断是否已过时。
37. **删"字段/参数/接口"前先看谁在用**（2026-09-30 实测）：`dashboard.py` 的
    `quality-distribution` **前端根本没用**，但它**有测试**、且学生端计划文档写着"保留"
    ⇒ 所以只摘掉恒为 0 的那一项，**没有**顺手删掉整个接口。
    ⇒ 判定顺序：**前端 → 测试 → 文档 → 再说要不要删**。
38. **⚠️ D6 文件"只提交我自己的改动"的可行做法**（2026-09-30 实测，P8 用上了）：
    目标文件**既在 D6 不动清单里、又有他人的未提交改动**时，**不要**整份 `git add`
    （会把别人的改动一起提交），也**不要**用 `git stash`（会把别人的改动临时抽走）。
    可行做法是把属于你的 hunk 单独抄成一个 patch，**只应用到 index**：
    ```bash
    git apply --cached --recount .dsh-tmp/only-mine.patch
    ```
    结果：`git diff --cached` 只有你的改动，`git diff`（工作区 vs index）仍原样保留别人的 ——
    **完全不触碰他人工作区**。提交时**切记不要再 `git add` 那个文件**（会前功尽弃）。
    P8 的 `docker-compose.yml` 就是这么做的：提交版只有"删 uploads 卷"两处，
    工作区版仍带他人的两处（nginx 挂载收窄 + `user: "root"`）。
39. **报告里的"待清理现场"要先实测**（2026-09-30 第二次踩到，见坑 34）：P8 四项里
    **两项早就被历轮 `cleanup_test_data.py` 清空了**（577 个测试 CSV → 0；报告孤儿 → 0）。
    直接开工就会去"清理"不存在的东西。⇒ 拿到一份"清单式"任务，**先逐条量一遍现状**。
40. **"删了卷但目录还在"不等于没删干净**（2026-09-30 实测）：删掉 `uploads` 卷挂载后
    容器里 `/app/uploads` **仍然存在** —— 那是 `Dockerfile.backend:38` 的
    `RUN mkdir -p /app/uploads /app/logs` 建的**镜像目录**，此前一直被卷遮住。
    ⇒ 判定挂载有没有生效要看 **`docker inspect <c> --format '{{range .Mounts}}...'`**，
    别看目录在不在。（同理：`grep` 判"某行删没删"时，**先确认命中的不是自己写的注释**。）

---

## 九、常用验收命令

```powershell
# 关键数据一行摘要（岗位数 / 五维有区分度 / 有摘要 / 有证书 / 有晋升）
docker exec career_postgres psql -U postgres -d career_planning -t -A -F' | ' -c "select (select count(*) from job_profiles), (select count(*) from job_profiles where (select count(distinct (e.value->>'score')) from jsonb_each(requirement_intensity) as e(key,value))>1), (select count(*) from job_profiles where coalesce(btrim(summary),'')<>''), (select count(*) from job_profiles where jsonb_typeof(certificates)='array' and certificates::text<>'[]');"

# DDL 幂等
docker exec -e PYTHONPATH=/app/backend -w /app/backend career_backend python scripts/apply_ddl.py
docker exec -e PYTHONPATH=/app/backend -w /app/backend career_backend python scripts/apply_ddl.py

# 全量回归
docker exec -e PYTHONPATH=/app/backend -e PYTHONIOENCODING=utf-8 -w /app/backend career_backend python -m pytest tests/test_core -q --tb=line -p no:cacheprovider
docker exec -e PYTHONPATH=/app/backend -e PYTHONIOENCODING=utf-8 -w /app/backend career_backend python -m pytest tests/test_api  -q --tb=line -p no:cacheprovider

# 真栈验收（容器内经真实 HTTP：多对多 + 省市级联 + 区级/链式地域收敛 + 删公司/删岗位 204；跑完自清理）
# **2026-09-29 起是 16 项**（§31.11 ① 新增 2 项：库内 '浙江'/'杭州' + 按「浙江/杭州」筛得到）
docker exec -e PYTHONPATH=/app/backend -e PYTHONIOENCODING=utf-8 -w /app/backend career_backend python scripts/acceptance_multimany_geo.py
# ⚠️ 要看退出码就先落变量：$out = docker exec ...; $LASTEXITCODE（直接接 | Select-String 会显示成 1）

# B3-1 链接富化真栈验收（真实 HTTP + 真实出网抓取 + SSRF 靶子 + 缓存复用）
# ⚠️ 这个脚本走**真实 HTTP**，所以**必须让后端进程带开关**（见坑 25）——
#    `-e` 加在脚本上只过得了脚本自己的守卫，后端仍是关的，富化断言会全红！
#    做法（坑 26）：先起临时第二后端，再让脚本打它；`--keep` 保留现场便于看 UI。
docker exec -e LINK_ENRICH_ENABLED=true -e LINK_ENRICH_LLM_ENABLED=true -e PYTHONIOENCODING=utf-8 `
  -w /app/backend career_backend python -m uvicorn app.main:app --host 0.0.0.0 --port 8002   # 后台作业
docker exec -e PYTHONPATH=/app/backend -e PYTHONIOENCODING=utf-8 `
  -e LINK_ENRICH_ENABLED=true -e LINK_ENRICH_LLM_ENABLED=true -w /app/backend career_backend `
  python scripts/acceptance_link_enrich.py --base http://localhost:8002 --keep
# **2026-09-30 起是 17 项**（原 19）：其中 2 项（"链接里的描述/公司已落进原始行"）只在
# 该行**通过质检**时才适用 —— 夹具的 TITLE_A 稳定被判 D，所以那 2 项按设计跳过（见计划 §34.4 注）。
# 同时新增一条直指「**不合格岗位不落库**」的断言：判 D 时会正向断言它**不在** job_raw_data 里。
# B3-2 的 LLM 层验收是**进程内**直调 `enrich_rows`，所以进程级 env 对它是成立的：
docker exec -e PYTHONPATH=/app/backend -e PYTHONIOENCODING=utf-8 `
  -e LINK_ENRICH_ENABLED=true -e LINK_ENRICH_LLM_ENABLED=true -w /app/backend career_backend `
  python scripts/acceptance_link_enrich_llm.py --with-real-page
# 跑完确认库里没留痕（期望 p/r/c/j/k/t 全 0、users=1）
docker exec career_postgres psql -U postgres -d career_planning -c "select (select count(*) from job_profiles) p,(select count(*) from job_raw_data) r,(select count(*) from companies) c,(select count(*) from data_import_jobs) j,(select count(*) from link_fetch_cache) k,(select count(*) from link_xpath_templates) t,(select count(*) from users) u;"

# 后端镜像重建（B3-1 加了 trafilatura；构建期间旧容器照常服务，构建成功再切换）
docker compose build backend
docker compose up -d backend

# 行政区划参考数据是否与数据源一致（需要外网）
python backend\scripts\build_geo_divisions.py --check

# 单键 + 删列的结构复核（任务 3 验收口径；期望 0 / 0 / 0 / 1 / 82 / 0）
docker exec career_postgres psql -U postgres -d career_planning -t -A -c "SELECT (SELECT count(*) FROM information_schema.columns WHERE table_name='job_profiles' AND column_name='company_id'), (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='i' AND c.relname IN ('ix_job_profiles_company_id','uq_job_profiles_title_company')), (SELECT count(*) FROM pg_constraint WHERE conname='fk_job_profiles_company_id'), (SELECT count(*) FROM pg_indexes WHERE indexname='uq_job_profiles_title_key'), (SELECT count(*) FROM job_profiles), (SELECT count(*) FROM (SELECT title_key FROM job_profiles GROUP BY title_key HAVING count(*)>1) d);"

# 数据卫生（跑完测试后；宿主跑）
$env:PYTHONPATH="backend"; python backend\scripts\cleanup_test_data.py --apply
```

**基线**（干净库，**P8 之后实测**）：`test_core` **944 passed / 3 failed（同一批容器 env 覆盖：
`APP_ENV`/`APP_PORT`/`LLM_FALLBACK_ORDER`）/ 110 skipped**；
`test_api` **247 passed / 27 skipped / 0 failed / 8 errors**（8 个 error ID 是既有 async
teardown 噪音，历次不变）。
（累计新增用例：B3-1 **+151**、B3-2 **+91**、B3-3 **+7**、§31.11 **+24**、P8 **−6**；起点是 677 passed。
P8 的 −6 是删掉死代码 `base.py` 时同步删掉的 `TestBaseAgent` 6 条，**不是退化**。）
⚠️ **跑回归前先清库**（否则演示/验收数据会让"断言全库"的用例变红，见坑 33）。
⚠️ **passed/skipped 会随库里的数据晃动**：`test_admin_jobs` 建完岗位**不清理**，于是
"库里有没有岗位"决定一批数据相关用例是 skip 还是 pass（实测同一套代码两次运行得到
246/27 与 253/20）→ **回归对账只看 `failed` 数**（0 变化才算没退化）；
要让 skip 数也稳定，每轮前先跑 `cleanup_test_data.py --apply`。

**行政区划参考数据**（任务 4 续）：产物 `backend/app/core/geo_divisions.py`
（**34 省级 / 384 第二级**）= 生成脚本 `backend/scripts/build_geo_divisions.py` 的输出；
要改数据/短名规则 → **改脚本再重跑**，别手改产物。`--check` 可校验产物是否与数据源一致（需要外网）。

**前端**（管理端）：`cd frontend/admin && npm run build`（= `vue-tsc -b` 类型检查 + `vite build`）；
构建产物刷进命名卷的完整命令见 §八 坑 9。

---

## 十、下一步候选（**用户尚未指派**，等他点一个）

> 用户上一轮只说「过」（只批准提交，没点下一项）。以下是待办方向与我当时的建议，
> **新对话应先问用户选哪个，别自己开工**。

| 方向 | 内容 | 备注 |
|---|---|---|
| ~~B3-3（收尾 P6）~~ | ~~导入页把 enrich 统计**专门展示**（命中模板数 / LLM 调用数 / **token 消耗** / 预算截断）~~ | ✅ **已完成并提交 `1783c0c`**（2026-09-29，计划 §32）：列表新增「链接富化」列 + 专用弹窗；顺带拆开 `budget_exceeded`（URL/LLM 两个上限）、新增 `rows_fields_filled`。备注里"要重建管理端前端 + 真实浏览器验证"已做（bundle 已刷进命名卷） |
| ~~P8 卫生项~~ | ~~`uploads/import` 里 577 个测试 CSV、报告 word 孤儿（22 条中 17 条文件不存在）、`base.py` 的 `ReActAgent` 死代码、`uploads` 命名卷未被使用~~ | ✅ **已完成并提交 `38759f4`**（2026-09-30，计划 §35）。**⚠️ 实测四项里两项早已不存在**（577 个 CSV → 0；报告孤儿 → 0，且那 22 条基本是测试账号造的）；另两项已做：删 `base.py`（生产零调用点）、删 `uploads` 命名卷（含 `docker-compose.yml` 两行） |
| **P7** | 知识库入库 + 嵌入 key；工具调用/token 统计 | 依赖检索类工具，价值要等数据 |
| ~~§31.11 两项~~ | ~~① 区级地域名收敛 ② 候选生成补英文模式~~ | ✅ **已完成并提交 `318aa04`**（2026-09-29，计划 §33）：① 改成 `kind` 感知（区级/链式收敛到正确**级别**，默认口径零破坏）② **改成 ASCII 词元匹配**（原文"补英文模式"的诊断是错的，见 §33.5 / 坑 34） |
| **等用户的岗位表** | 含公司 / 城市 / 薪资 / 链接的表 | 到了之后这套东西才能真正跑出内容；也才好按真实数据回头调候选与口径 |
| ~~L4 冲突裁决~~ | ~~让模型改掉表格已有值~~ | ⏸ **用户裁决：等含链接的真实数据到位后重开**（2026-09-29） |

**另外四件"报告未改"的待裁决项**（都在 §七）：`processing` 任务无启动对账、
`link_fetch` 无频率限制、`db_writer` 工具无质量闸门（§七 第 10 条）、
**上传落盘依赖 bind mount**（§七 第 11 条，P8 带出来的）。
（§七 里原来的"区级地域名 / 英文候选"两项 —— **已随 §31.11 落地，不再是待裁决项**；
裸区名歧义已另立为 §七 第 9 条。）
