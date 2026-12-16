"""确定型工作流 —— L1 路由命中后执行，**0 token**。

用户对 chat 的定位（§11 原话）："能走工作流就不用 agent，agent 只用于复杂场景下的
决策判断"。所以这里的每个工作流都必须是**纯确定性**的：只查 DB + 套规则，
**绝不调用任何模型**（因此也绝不会因为"没绑 default 模型"而失败）。

契约::

    async def workflow(session: AsyncSession, ctx: WorkflowContext) -> WorkflowResult

- ``text``：给用户看的文字（仍会走输出侧合规，统一追加免责声明）
- ``viz``：``list[dict]``，可为空；契约见 ``app/core/chat/viz.py``

新增工作流：写函数 → 注册进 ``WORKFLOWS`` → 在 ``router.L1_RULES`` 里加规则。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.chat.sources import aggregate_source, job_source, snapshot_source
from app.core.chat.viz import bar_option, echarts_viz, radar_option, table_viz
from app.core.resume_agent.schemas import TOP_DIMENSIONS
from app.domain.models.job import JobProfile
from app.domain.services.match_record_service import get_snapshot_match_records
from app.domain.services.snapshot_service import get_latest_snapshot

#: 「岗位列表」默认给多少条 / 上限（防止一条消息塞进上百行表格）
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200

#: 「我的匹配结果」默认给多少条 / 上限（匹配榜本来就只有 top-K，不必给太多）
DEFAULT_MATCH_LIMIT = 10
MAX_MATCH_LIMIT = 50


@dataclass
class WorkflowResult:
    """工作流的产出。

    ``sources``（#21，2026-10-22）：这条回答的**结构化依据**，契约见
    ``app/core/chat/sources.py``。工作流通常比 agent 更清楚自己查了哪些行，
    所以由工作流自己填，而不是事后猜。
    """

    text: str
    viz: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class WorkflowContext:
    """工作流的运行时入参 —— 工作流**只能**从这里拿参数与身份，别处不许取。"""

    params: dict[str, Any]
    user_id: int


WorkflowFn = Callable[[AsyncSession, WorkflowContext], Awaitable[WorkflowResult]]


# ── 岗位名 → 大类 ────────────────────────────────────────────────────────────
#
# 库里 82 条真实画像的 `industry` / `salary_range` **填充率都是 0**
# （导入源是"职业发展路线表"，压根没有这几列；`company_id` 那一列 2026-09-27 任务 3 已删除），
# 所以任何"按行业/薪资/公司分布"的图都是编的。而按**岗位名**归类是有依据的 ——
# 那 82 个名字本身就是一套岗位分类学。
#
# 顺序即优先级，三条容易踩的：
#   ① `JavaScript` 必须排在 `Java` 前面，否则会被「后端/语言」抢走；
#   ② `游戏测试` / `测试经理` 要落进「测试」，不能落进「前端/游戏」或「项目/管理」；
#   ③ `语音/视频/图形开发` 是媒体开发 —— 所以「算法/AI」的关键词都写成**完整词**
#      （`语音算法` 而不是 `语音`），否则它会被误判成算法岗。
TITLE_CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "算法 / AI",
        (
            "算法",
            "机器学习",
            "深度学习",
            "大模型",
            "数据挖掘",
            "自动驾驶",
            "SLAM",
            "自然语言处理",
            # AI 采集进来的岗位名多是"AI应用开发""AI 开发工程师"这类说法，
            # 不含上面的学术词（2026-12-15 补：真数据里 `AI应用开发` 落进了「其他」）。
            "人工智能",
            "ai应用",
            "ai 应用",
            "ai开发",
            "ai 开发",
        ),
    ),
    (
        "数据",
        ("数据开发", "数据仓库", "ETL", "数据架构", "爬虫", "数据采集", "数据治理", "数据标注"),
    ),
    ("测试", ("测试",)),
    (
        "前端 / 客户端 / 游戏",
        ("前端", "JavaScript", "Android", "iOS", "U3D", "UE4", "Cocos", "技术美术", "语音/视频/图形"),
    ),
    (
        "运维 / 网络 / 安全 / 支持",
        ("运维", "IT技术支持", "网络", "安全", "系统", "DBA", "维修", "电脑"),
    ),
    ("项目 / 管理 / 实施", ("项目经理", "项目管理", "实施", "需求分析", "项目专员", "技术经理")),
    ("售前 / 客户", ("售前", "销售技术", "技术支持", "客户成功")),
    ("高管 / 架构", ("架构师", "技术总监", "CTO", "CIO", "技术合伙人")),
    ("文档", ("文档",)),
    (
        "后端 / 语言",
        (
            "Java",
            "C/C++",
            "PHP",
            "Python",
            "C#",
            ".NET",
            "Golang",
            "Node",
            "全栈",
            "后端",
            "区块链",
            "GIS",
            "高性能计算",
        ),
    ),
    # ── 业务岗类目（2026-10-04 补）────────────────────────────────────────────
    # 为什么补：上面的类目是**技术岗视角**，而真实导入的比赛数据（智联招聘 524 行）
    # 以**销售 / 客服 / 运营 / 法务 / 翻译 / 行政**为主 —— 实测 47 个真导入岗位名里
    # **34 个**落进 `其他`（`test_chat_workflows.py::test_every_real_title_is_classified`
    # 就是看住这条的）。落进「其他」意味着学生问"有哪些销售岗"时，岗位分布图会把这些
    # 岗位全塞进一个兜底桶，等于这个模块对真实数据不可用。
    #
    # ⚠️ 顺序即优先级（`classify_title` 第一个命中即返回），所以：
    #   * 这些类目**放在最后** → 技术岗类目保持原优先级，不会把既有归类改掉；
    #   * `客服 / 审核` 排在 `运营 / 市场` 之前，否则"内容审核"会被"内容"抢走；
    #   * `法务` 排在 `人力 / 行政` 之前，否则"律师助理"会被"助理"抢走；
    #   * 故意**不**收录光秃秃的"顾问"，否则"猎头顾问"会被"咨询/顾问"抢走。
    ("客服 / 审核", ("客服", "售后", "呼叫中心", "内容审核", "审核", "客诉")),
    (
        "销售 / BD / 推广",
        ("销售", "BD", "商务拓展", "推广", "地推", "渠道", "大客户", "招商", "门店"),
    ),
    ("法务 / 合规 / 知识产权", ("法务", "律师", "合规", "知识产权", "专利", "商标", "诉讼")),
    ("翻译 / 语言", ("翻译", "译员", "英语", "日语", "韩语", "外贸")),
    ("培训 / 教育", ("培训", "讲师", "教师", "教研", "课程", "助教")),
    ("科研 / 质量 / 统计", ("科研", "研究", "质检", "质量", "统计", "化验", "检测", "试验")),
    ("运营 / 市场", ("运营", "市场", "新媒体", "电商", "编辑", "策划")),
    (
        "人力 / 行政",
        (
            "招聘", "猎头", "人事", "人力", "HR", "行政", "助理", "秘书", "总助",
            "档案", "资料", "管培", "储备干部", "储备经理", "文员", "前台",
        ),
    ),
    ("咨询 / 招投标", ("咨询", "招投标", "投标", "招标", "标书", "造价")),
)

#: 一个关键词都没命中的兜底类目（**应当尽量为 0** —— 见
#: ``test_core/test_chat_workflows.py`` 里"全部 82 条都能归类"的断言）
OTHER_CATEGORY = "其他"


def classify_title(title: str) -> str:
    """把岗位名归进一个大类（第一个命中的关键词决定，**大小写不敏感**）。"""
    lowered = (title or "").lower()
    for category, keywords in TITLE_CATEGORIES:
        for keyword in keywords:
            if keyword.lower() in lowered:
                return category
    return OTHER_CATEGORY


# ── 工作流实现 ───────────────────────────────────────────────────────────────


async def job_catalog(session: AsyncSession, ctx: WorkflowContext) -> WorkflowResult:
    """岗位目录 / 岗位大类分布 —— 全部基于 ``job_profiles`` 的**岗位名**。

    ``params``：
        - ``mode``：``"list"``（默认，给表格）或 ``"distribution"``（给柱状图）
        - ``limit``：``list`` 模式下的条数（1..``MAX_LIST_LIMIT``）
    """
    mode = str(ctx.params.get("mode") or "list")

    total = (await session.execute(select(func.count()).select_from(JobProfile))).scalar() or 0
    if total == 0:
        return WorkflowResult(text="库里目前还没有岗位数据，等导入完成后我再帮你统计。")

    if mode == "distribution":
        titles = (await session.execute(select(JobProfile.title))).scalars().all()
        counts: dict[str, int] = {}
        for title in titles:
            category = classify_title(title)
            counts[category] = counts.get(category, 0) + 1
        ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))

        top = "、".join(f"{name}（{count}）" for name, count in ordered[:3])
        text = (
            f"库里目前有 {total} 个岗位，按岗位名可以归成 {len(ordered)} 个大类。\n"
            f"数量最多的三类是：{top}。\n"
            "下面是完整分布（按数量从多到少）。"
        )
        viz = [
            echarts_viz(
                "bar",
                "岗位大类分布",
                bar_option(
                    [name for name, _ in ordered],
                    [count for _, count in ordered],
                    series_name="岗位数",
                ),
            )
        ]
        return WorkflowResult(text=text, viz=viz, sources=[aggregate_source(total)])

    limit = _clamp_limit(ctx.params.get("limit"))
    rows = (
        await session.execute(
            select(JobProfile.id, JobProfile.title).order_by(JobProfile.id).limit(limit)
        )
    ).all()
    titles = [title for _, title in rows]
    shown = len(titles)
    more = "" if shown >= total else f"（共 {total} 个，这里只列出前 {shown} 个）"
    text = f"库里目前有 {total} 个岗位，下面按入库顺序列出前 {shown} 个。{more}".strip()
    return WorkflowResult(
        text=text,
        viz=[table_viz("岗位列表", ["#", "岗位名称"], [[i + 1, t] for i, t in enumerate(titles)])],
        # #21：列出来的每一行都能追溯回具体岗位画像
        sources=[job_source(job_id, title) for job_id, title in rows],
    )


def _clamp_limit(raw: Any) -> int:
    """把工作流入参里的 ``limit`` 收敛成合法整数（脏输入不抛错，退回默认值）。"""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_LIST_LIMIT
    return max(1, min(value, MAX_LIST_LIMIT))


def _clamp_match_limit(raw: Any) -> int:
    """匹配结果条数的收敛（默认 10、上限 50），脏输入不抛错。"""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MATCH_LIMIT
    return max(1, min(value, MAX_MATCH_LIMIT))


# ── 「我的」类工作流（#13，2026-10-22）：纯读库、0 token ────────────────────────
#
# 为什么值得抢过来：这两类问题的答案**完全由库里已有数据决定**，让模型自由发挥只会
# 多花 token + 多一次幻觉机会。与 `job_catalog` 一样守住"绝不调模型"的底线。


async def my_snapshot(session: AsyncSession, ctx: WorkflowContext) -> WorkflowResult:
    """我的能力画像（六维雷达）—— 读最近一次快照，**不改任何数据**。"""
    snapshot = await get_latest_snapshot(session, ctx.user_id)
    if snapshot is None:
        return WorkflowResult(
            text=(
                "你还没有能力画像。先去「简历」页上传简历并完成画像分析，"
                "之后我就能按你的六维分数给建议了。"
            )
        )

    scores = snapshot.six_dim_scores_json or {}
    dimensions = list(TOP_DIMENSIONS)
    # ⚠️ 缺维必须留 None（ECharts 断开），**不能**用 0 顶替 —— 0 会被读成"这一维极差"
    values: list[float | None] = [
        float(scores[dim]) if isinstance(scores.get(dim), (int, float)) else None
        for dim in dimensions
    ]
    missing = [dim for dim, value in zip(dimensions, values, strict=True) if value is None]
    scored = sorted(
        ((dim, value) for dim, value in zip(dimensions, values, strict=True) if value is not None),
        key=lambda kv: -kv[1],
    )

    lines = [f"这是你最近一次能力画像（快照 #{snapshot.id}）。"]
    if scored:
        lines.append("目前最强的两项是：" + "、".join(f"{dim}（{value:g}/5）" for dim, value in scored[:2]) + "。")
    else:
        lines.append("这次快照里还没有六维分数（画像分析可能没跑完）。")
    if missing:
        lines.append(f"还有 {len(missing)} 个维度没有打分：" + "、".join(missing) + "。")

    return WorkflowResult(
        text="\n".join(lines),
        viz=[echarts_viz("radar", "你的六维能力画像", radar_option(dimensions, {"我的画像": values}))],
        sources=[snapshot_source(snapshot.id)],
    )


async def my_matches(session: AsyncSession, ctx: WorkflowContext) -> WorkflowResult:
    """我的匹配结果（只读最近一次匹配榜）—— **不会触发**新的匹配运行。

    走 `run_matching` 既慢又会覆盖上一轮明细；学生问"我的匹配结果"时只是想看看已有的榜。
    """
    snapshot = await get_latest_snapshot(session, ctx.user_id)
    if snapshot is None:
        return WorkflowResult(
            text="你还没有能力画像，所以还没有匹配结果。先到「简历」页完成画像分析。"
        )

    limit = _clamp_match_limit(ctx.params.get("limit"))
    records = await get_snapshot_match_records(session, snapshot_id=snapshot.id, limit=limit)
    if not records:
        return WorkflowResult(
            text=(
                f"你最近一次画像（快照 #{snapshot.id}）还没有匹配结果。"
                "到「匹配」页点一次「开始匹配」就能生成。"
            ),
            sources=[snapshot_source(snapshot.id)],
        )

    rows = [
        [
            item["rank"],
            item["title"],
            "—" if item["score"] is None else round(float(item["score"]) * 100, 1),
        ]
        for item in records
    ]
    # 2026-10-24：这批结果如果是**兜底**产出的，必须说清楚 ——
    # 否则学生会把"参考岗位"当成"匹配结论"（兜底分数上限也更低）。
    fallback = next((item.get("fallback") for item in records if item.get("fallback")), None)
    note = ""
    if fallback == "relaxed_distance":
        note = "\n\n⚠️ 本次匹配放宽了相似度阈值（原阈值下没有岗位命中），结果仅供参考。"
    elif fallback == "rule_only":
        note = (
            "\n\n⚠️ 本次结果**未使用向量相似度**（画像向量或岗位向量不可用），"
            "只按六维画像与核心技能计算，分数上限更低。"
        )
    elif fallback == "catalog":
        note = (
            "\n\n⚠️ 当前没有可用于匹配的岗位画像，下面是库里最新入库的岗位，"
            "**不代表匹配结论**。"
        )

    return WorkflowResult(
        text=(
            f"这是你最近一次匹配（快照 #{snapshot.id}）的结果，按匹配分从高到低取前 {len(records)} 条。"
            "匹配分是 0~100 的百分制。" + note
        ),
        viz=[table_viz("我的匹配结果", ["排名", "岗位", "匹配分"], rows)],
        sources=[job_source(item["job_id"], item["title"]) for item in records],
    )


#: 工作流注册表：``路由规则里的 workflow 名`` → 实现
WORKFLOWS: dict[str, WorkflowFn] = {
    "job_catalog": job_catalog,
    "my_snapshot": my_snapshot,
    "my_matches": my_matches,
}


async def run_workflow(name: str, session: AsyncSession, ctx: WorkflowContext) -> WorkflowResult:
    """按名字跑一个工作流（名字不存在直接抛 —— 那是代码 bug，不该被静默吞掉）。"""
    workflow = WORKFLOWS.get(name)
    if workflow is None:
        raise KeyError(f"未注册的工作流：{name!r}（已注册：{sorted(WORKFLOWS)}）")
    return await workflow(session, ctx)


__all__ = [
    "DEFAULT_LIST_LIMIT",
    "DEFAULT_MATCH_LIMIT",
    "MAX_LIST_LIMIT",
    "MAX_MATCH_LIMIT",
    "OTHER_CATEGORY",
    "TITLE_CATEGORIES",
    "WORKFLOWS",
    "WorkflowContext",
    "WorkflowResult",
    "classify_title",
    "job_catalog",
    "my_matches",
    "my_snapshot",
    "run_workflow",
]
