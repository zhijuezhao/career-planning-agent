from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, StateGraph
from loguru import logger

from app.infrastructure.database import async_session_factory


class JobImportState(TypedDict, total=False):
    """State for the job import pipeline.

    All fields are optional (total=False) so nodes can incrementally
    populate the state as the pipeline progresses.
    """
    # Input
    file_path: str
    sheet_name: str | int
    nrows: int | None
    #: F2：采集行直接入管线（P0-3），不再只能从 Excel 文件进入
    raw_rows: list[dict]
    source: str
    quality_mode: str
    skip_portrait: bool
    skip_link_enrich: bool
    #: F2 自动化：只写 raw，画像由后续聚合统一生成，避免逐行写空壳 profile
    raw_only: bool
    #: 表结构检测结果（A/B 层）：体裁 + 字段集合，见 `schema_detect.normalize_rows`
    schema_profile: dict

    # Stage 2: Clean
    cleaned_rows: list[dict]

    # Stage 3: Dedup
    deduped_rows: list[dict]
    #: B2（2026-10-03）：逐级删除数 + 「单级删除比例过高」告警，供 `_import_runner` 落库
    dedup_stats: dict

    # Stage 3.5: Link Enrich（B3-1，零 LLM）
    #: 富化后的行（字段已按「表格值优先」补齐）。**放质检之前**：链接补出来的
    #: 公司/薪资/描述参与质检，本来就该判 C/B 的行不会因"表格没写"被误判 D。
    enriched_rows: list[dict]
    link_enrich_stats: dict

    # Stage 4: Quality Judge
    quality_results: list[dict]
    passed_rows: list[dict]       # A/B/C grade rows
    rejected_rows: list[dict]     # D grade rows

    # Stage 5: Extract
    extracted_rows: list[dict]

    # Stage 6: Portrait
    portrait_rows: list[dict]
    #: 画像成功/失败计数（2026-09-27 新增）。原先 portrait 失败会静默返回默认值，
    #: `stats` 里只写 `persist.failed: 0` → 82 行里 73 行是默认值却"显示成功"（§20.1）。
    portrait_stats: dict

    # Stage 7: Persist（B2-2）
    persist_stats: dict

    # Output
    total_input: int
    total_passed: int
    total_rejected: int
    total_exported: int

    # Control
    status: str
    error_message: str | None


async def node_load_data(state: JobImportState) -> dict:
    # P0-3：采集工作流已经把标准化行放进 state；不再强制读 file_path。
    if state.get("raw_rows"):
        rows = state["raw_rows"]
        logger.info("Import: raw rows from collector | rows={}", len(rows))
        return {
            "raw_rows": rows,
            "total_input": len(rows),
            "schema_profile": state.get("schema_profile") or {"genre": "job_posting"},
            "status": "loaded",
        }

    from app.core.job_agent.tools.data_loader import load_excel_data

    result = await load_excel_data.ainvoke({
        "file_path": state["file_path"],
        "sheet_name": state.get("sheet_name", 0),
        "nrows": state.get("nrows"),
    })

    # S7-3 修复：读取失败必须显式冒泡。
    # `load_excel_data` 失败时返回 {"total": 0, "rows": [], "error": "..."}，
    # 原先只取 rows → 损坏/不可读的文件会被当成「空表」一路跑完并报 completed，
    # 调用方看不到任何原因（实测：64 字节垃圾 .xlsx 被判 completed）。
    if result.get("error"):
        logger.error("Import: data load failed | error={}", result["error"])
        return {
            "raw_rows": [],
            "total_input": 0,
            "status": "failed",
            "error_message": str(result["error"]),
        }

    raw_rows = result.get("rows", [])
    logger.info("Import: data loaded | rows={}", len(raw_rows))
    return {
        "raw_rows": raw_rows,
        "total_input": len(raw_rows),
        "schema_profile": result.get("schema") or {},
        "status": "loaded",
    }


async def node_clean_data(state: JobImportState) -> dict:
    from app.core.job_agent.tools.pre_cleaner import clean_job_data

    result = await clean_job_data.ainvoke({"rows": state["raw_rows"]})
    cleaned = result.get("cleaned_rows", [])
    logger.info("Import: data cleaned | rows={}", len(cleaned))
    return {"cleaned_rows": cleaned, "status": "cleaned"}


async def node_dedup(state: JobImportState) -> dict:
    from app.core.job_agent.tools.dedup import deduplicate_jobs

    result = await deduplicate_jobs.ainvoke({"rows": state["cleaned_rows"]})
    deduped = result.get("deduped_rows", [])
    logger.info(
        "Import: dedup completed | identity={} title_company={} fuzzy={} remaining={}",
        result.get("exact_dedup_count", 0),
        result.get("title_company_dedup_count", 0),
        result.get("fuzzy_dedup_count", 0),
        len(deduped),
    )
    # B2 护栏可见化：把逐级删除数与告警带回 state，供 `_import_runner` 落库。
    # 只写日志的话，管理员在工单上仍然看不到"这次删了很多"（事故当年级联删 99% 却报 completed）。
    return {
        "deduped_rows": deduped,
        "dedup_stats": {
            "input": len(state["cleaned_rows"]),
            "kept": len(deduped),
            "identity_removed": int(result.get("exact_dedup_count") or 0),
            "title_company_removed": int(result.get("title_company_dedup_count") or 0),
            "fuzzy_removed": int(result.get("fuzzy_dedup_count") or 0),
            "identity_count": int(result.get("identity_count") or 0),
            "alerts": list(result.get("dedup_alerts") or []),
        },
        "status": "deduped",
    }


async def node_link_enrich(state: JobImportState) -> dict:
    """第 3.5 阶段（B3-1）：用表格里的链接补齐字段。**零 LLM**。

    位置是**去重之后、质检之前**（2026-09-27 用户拍板）：

    - 去重之后：同一岗位的多行只抓一次，省 HTTP；
    - 质检之前：质检按「信息完整性/描述质量/薪资信息」判 D。如果链接里明明有
      公司/薪资/描述，却因为**表格没写**被判 D 丢掉，那富化就白做了 ——
      链接值先合并进来，质检看到的才是这一行的真实完整度。

    开关关闭（`LINK_ENRICH_ENABLED=false`，默认）时只回统计、**不动数据**：
    上线初期代码在库里但不出网（主计划 §4.5）。
    """
    from app.core.link_enrich import EnrichConfig, enrich_rows
    from app.infrastructure.database import async_session_factory

    cfg = EnrichConfig.from_settings()
    rows = state.get("deduped_rows") or []
    if state.get("skip_link_enrich"):
        return {
            "enriched_rows": rows,
            "link_enrich_stats": {"skipped": True, "reason": "collect_pipeline"},
            "status": "enriched",
        }
    if not cfg.enabled:
        logger.info("Import: link enrich 未启用，跳过 | rows={}", len(rows))
        return {"link_enrich_stats": {"enabled": False, "rows_scanned": len(rows)}}

    # 缓存表要读写，所以这里自己开 session（与 node_persist 同一做法：
    # 节点不接收外部 session，避免长事务跨阶段持有连接）
    async with async_session_factory() as session:
        try:
            enriched, stats = await enrich_rows(rows, session=session, config=cfg)
            await session.commit()
        except Exception:
            await session.rollback()
            raise

    return {"enriched_rows": enriched, "link_enrich_stats": stats, "status": "enriched"}


async def node_quality_judge(state: JobImportState) -> dict:
    import json

    from app.core.job_agent.tools.quality_judge import quality_judge

    passed: list[dict] = []
    rejected: list[dict] = []
    results: list[dict] = []

    # 采集管线用规则闸门：标题/描述/薪资已在 collect.gates 检查过，不再烧一次 LLM。
    if state.get("quality_mode") == "rule":
        for row in state.get("enriched_rows") or state["deduped_rows"]:
            passed.append({**row, "quality_grade": "B", "quality_reason": "collect_rule_pass"})
        logger.info("Import: quality rule mode | passed={}", len(passed))
        return {
            "quality_results": [
                {"grade": "B", "reason": "collect_rule_pass", "row": row} for row in passed
            ],
            "passed_rows": passed,
            "rejected_rows": [],
            "status": "quality_checked",
        }

    # 按体裁选评分口径（A/B 层）：职业发展路线表用自适应口径，否则会被结构性判 D
    genre = str((state.get("schema_profile") or {}).get("genre") or "job_posting")

    # 优先用链接富化后的行（`node_link_enrich` 未产出时回落去重结果）
    for row in state.get("enriched_rows") or state["deduped_rows"]:
        job_data_str = json.dumps(row, ensure_ascii=False)
        judge_result = await quality_judge.ainvoke({"job_data": job_data_str, "genre": genre})
        results.append(judge_result)

        if judge_result.get("grade") == "D":
            rejected.append(row)
        else:
            passed.append(row)

    logger.info(
        "Import: quality judged | genre={} passed={} rejected={}",
        genre,
        len(passed),
        len(rejected),
    )
    return {
        "quality_results": results,
        "passed_rows": passed,
        "rejected_rows": rejected,
        "total_passed": len(passed),
        "total_rejected": len(rejected),
        "status": "judged",
    }


async def node_extract(state: JobImportState) -> dict:
    """逐行抽结构化字段（LLM）。

    边界与兜底：
    - **并发限流**：以前是一行一行串行 await，24 条样本光抽取就要 2~3 分钟；
      这里用信号量把并发压到 `import_extract_concurrency`（默认 3），既缩短耗时
      又不会把模型服务打到限流。
    - **顺序不变**：结果按输入下标回填，`merge_rows_for_persist` 依赖逐行对齐。
    - **单行失败不影响整批**：`job_extractor` 内部已回落默认结构；万一它抛异常，
      这里也只会让这一行是空提取，不会让整批入库失败。
    """
    import asyncio

    from app.config import get_settings
    from app.core.job_agent.tools.job_extractor import job_extractor

    rows = state["passed_rows"]
    extracted: list[dict] = [{} for _ in rows]
    if not rows:
        return {"extracted_rows": extracted, "status": "extracted"}

    concurrency = max(1, int(getattr(get_settings(), "import_extract_concurrency", 3) or 3))
    semaphore = asyncio.Semaphore(concurrency)

    async def _extract_one(index: int, row: dict) -> None:
        async with semaphore:
            try:
                result = await job_extractor.ainvoke({"job_text": _row_to_text(row)})
                extracted[index] = result if isinstance(result, dict) else {}
            except Exception as exc:  # noqa: BLE001 - 单行抽取失败不该拖垮整批
                logger.warning(
                    "Import: 抽取单行失败（该行按空提取继续）| index={} | error={}", index, exc
                )

    await asyncio.gather(*(_extract_one(i, row) for i, row in enumerate(rows)))
    logger.info(
        "Import: extraction completed | rows={} | concurrency={}", len(extracted), concurrency
    )
    return {"extracted_rows": extracted, "status": "extracted"}


async def node_portrait(state: JobImportState) -> dict:
    # 采集管线只写 raw，画像由聚合阶段统一生成，避免逐行空壳 profile
    if state.get("skip_portrait"):
        logger.info("Import: portrait skipped | collect pipeline")
        return {
            "portrait_rows": [],
            "portrait_stats": {"skipped": True, "reason": "collect_aggregate_later"},
            "total_exported": len(state.get("passed_rows") or []),
            "status": "completed",
        }
    import asyncio
    import json

    from app.config import get_settings
    from app.core.job_agent.tools.portrait_builder import portrait_builder

    rows = state["passed_rows"]
    portraits: list[dict] = [{} for _ in rows]
    failed = 0
    errors: list[str] = []

    # 与 extract 同样的边界：并发限流 + 按输入下标回填（保持行对齐）+ 单行失败不炸整批。
    concurrency = max(1, int(getattr(get_settings(), "import_extract_concurrency", 3) or 3))
    semaphore = asyncio.Semaphore(concurrency)

    async def _build_one(index: int, row: dict) -> tuple[int, dict]:
        async with semaphore:
            try:
                job_data_str = json.dumps(row, ensure_ascii=False)
                result = await portrait_builder.ainvoke({"job_data": job_data_str})
                return index, result if isinstance(result, dict) else {}
            except Exception as exc:  # noqa: BLE001 - 单行画像失败按"失败但继续"处理
                return index, {"portrait_ok": False, "portrait_error": str(exc)[:200]}

    for index, result in await asyncio.gather(*(_build_one(i, r) for i, r in enumerate(rows))):
        portraits[index] = result
        # 2026-09-27：portrait 失败**必须可见**（`portrait_builder` 会返回 portrait_ok=False
        # 并**仍然**给一份默认结构，好让流水线继续）—— 否则又会出现"导入显示 100% 成功、
        # 画像其实全是默认值"（#853 的 82 行里 73 行如此，见 §20.1）。
        if not result.get("portrait_ok", True):
            failed += 1
            if len(errors) < 5:
                title = (rows[index] or {}).get("title") or "未知岗位"
                errors.append(f"{title}：{result.get('portrait_error')}"[:200])
            logger.warning(
                "Import: 画像生成失败（将落默认值）| title={!r} | error={}",
                (rows[index] or {}).get("title"),
                result.get("portrait_error"),
            )

    logger.info(
        "Import: portraits generated | rows={} | failed={} | concurrency={}",
        len(portraits),
        failed,
        concurrency,
    )
    return {
        "portrait_rows": portraits,
        "portrait_stats": {
            "total": len(portraits),
            "ok": len(portraits) - failed,
            "failed": failed,
            "errors": errors,
        },
        "total_exported": len(portraits),
        "status": "completed",
    }


def _row_to_text(row: dict) -> str:
    """Convert a job data row to a plain-text representation for extraction."""
    parts = []
    for key in ("title", "company", "city", "salary", "industry", "description", "requirements"):
        val = row.get(key)
        if val:
            parts.append(f"{key}: {val}")
    return "\n".join(parts)


def _overlay_non_empty(target: dict, source: dict) -> None:
    """把 source 里**有值**的键覆盖到 target（空值视为「本次没提供」）。

    为什么不能直接 `target.update(source)`：表格的空单元格清洗后仍是 `company: None`
    这样的键，直接 update 会把 LLM 提取阶段补好的公司名**抹掉**
    （实测：AI 从岗位描述里解析出公司名，落库却成了 NULL）。
    与 `job_persist_service._pick` 保持同一语义：空值不覆盖已有值。
    """
    for key, value in source.items():
        if value not in (None, "", [], {}):
            target[key] = value


def merge_rows_for_persist(state: JobImportState) -> list[dict]:
    """把流水线产物合并成可落库的行（B2-2）。

    合并顺序 = 优先级从低到高：LLM 提取 → LLM 画像 → **清洗后的原表行**。
    即「表格值优先」（与 §4.3 的链接合并规则同一原则）：LLM 只补表格缺的字段，
    不覆盖导入表里的原文（title/company/city/salary/description/requirements）。

    ⚠️ 空值不参与覆盖：表格「公司名称」列是空单元格（清洗后 `company: None`）时，
    LLM 从岗位描述里解析出的公司会保留 —— 这正是「AI 解析填入公司字段」的路径；
    表格里写了公司则仍然以表格为准。
    """
    rows = state.get("passed_rows") or []
    extracted = state.get("extracted_rows") or []
    portraits = state.get("portrait_rows") or []

    merged: list[dict] = []
    for index, row in enumerate(rows):
        data: dict = {}
        if index < len(extracted) and isinstance(extracted[index], dict):
            _overlay_non_empty(data, extracted[index])
        if index < len(portraits) and isinstance(portraits[index], dict):
            _overlay_non_empty(data, portraits[index])
        if isinstance(row, dict):
            _overlay_non_empty(data, row)
        merged.append(data)
    return merged


async def node_persist(state: JobImportState) -> dict:
    """第 7 阶段（B2-2）：把通过质检的行落库 —— job_raw_data + job_profiles(+companies)。

    单行失败只计入 `persist_stats.failed`，不影响整单（导入是批量场景）。
    行级统计见 `data_import_jobs.stats.persist`。

    **2026-09-30 用户要求：原始数据里不存不合格岗位** —— 质检 D 级行**不写**
    `job_raw_data`（此前 C 层 2026-09-26 会把 D 级行以 `source=import:rejected`、
    `is_active=False` 归档）。D 级行的原因仍由 `_import_runner` 写进工单 errors
    （最多 20 条），保证"为什么被拒"依旧可见。
    """
    from app.domain.services.job_persist_service import persist_import_rows

    rows = merge_rows_for_persist(state)
    if not rows:
        logger.info("Import: nothing to persist | passed=0")
        return {
            "persist_stats": {
                "raw_written": 0,
                "profiles_new": 0,
                "profiles_updated": 0,
                "failed": 0,
            },
            "status": "completed",
        }

    async with async_session_factory() as session:
        try:
            if state.get("raw_only"):
                from app.domain.services.job_persist_service import write_raw_job

                written = failed = 0
                for row in rows:
                    try:
                        await write_raw_job(session, row)
                        written += 1
                    except Exception as exc:  # noqa: BLE001 - 单行失败不拖垮整批
                        failed += 1
                        logger.warning("Raw-only persist failed | title={} | {}", row.get("title"), exc)
                await session.commit()
                return {
                    "persist_stats": {
                        "raw_written": written,
                        "profiles_new": 0,
                        "profiles_updated": 0,
                        "failed": failed,
                        "raw_only": True,
                    },
                    "status": "completed",
                }
            stats = await persist_import_rows(session, rows)
            await session.commit()
        except Exception:
            await session.rollback()
            raise

    logger.info(
        "Import: persisted | raw={} new={} updated={} failed={}",
        stats["raw_written"],
        stats["profiles_new"],
        stats["profiles_updated"],
        stats["failed"],
    )
    return {"persist_stats": stats, "status": "completed"}


async def run_rows_pipeline(
    rows: list[dict],
    *,
    source: str = "collect",
    quality_mode: str = "rule",
    skip_link_enrich: bool = True,
    skip_portrait: bool = True,
    raw_only: bool = True,
) -> dict:
    """F2 自动化入口：采集行走完整清洗/去重/质检/抽取，默认只落 raw。

    画像与岗位画像由后续 `aggregate_roles(min_postings=10)` 统一生成，禁止逐行
    写空壳 `job_profiles`。
    """
    graph = compile_import_pipeline()
    payload: JobImportState = {
        "raw_rows": rows,
        "source": source,
        "schema_profile": {"genre": "job_posting"},
        "quality_mode": quality_mode,
        "skip_link_enrich": skip_link_enrich,
        "skip_portrait": skip_portrait,
        "raw_only": raw_only,
    }
    state: dict = {}
    async for chunk in graph.astream(payload, stream_mode="updates"):
        for _node, update in (chunk or {}).items():
            state.update(update or {})
            if state.get("error_message") or state.get("status") == "failed":
                raise RuntimeError(state.get("error_message") or "pipeline failed")
    return state


def build_import_pipeline() -> StateGraph:
    graph = StateGraph(JobImportState)

    graph.add_node("load_data", node_load_data)
    graph.add_node("clean_data", node_clean_data)
    graph.add_node("dedup", node_dedup)
    graph.add_node("link_enrich", node_link_enrich)
    graph.add_node("quality_judge", node_quality_judge)
    graph.add_node("extract", node_extract)
    graph.add_node("portrait", node_portrait)
    graph.add_node("persist", node_persist)

    graph.set_entry_point("load_data")
    graph.add_edge("load_data", "clean_data")
    graph.add_edge("clean_data", "dedup")
    graph.add_edge("dedup", "link_enrich")
    graph.add_edge("link_enrich", "quality_judge")
    graph.add_edge("quality_judge", "extract")
    graph.add_edge("extract", "portrait")
    graph.add_edge("portrait", "persist")
    graph.add_edge("persist", END)

    return graph


def compile_import_pipeline():
    return build_import_pipeline().compile()
