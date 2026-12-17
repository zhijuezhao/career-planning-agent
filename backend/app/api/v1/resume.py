from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from loguru import logger
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1._params import IDPath
from app.api.v1.auth import require_auth
from app.config import get_settings
from app.core.dimensions.rubrics import RUBRIC_VERSION
from app.core.rate_limit import check_resume_upload
from app.core.resume_agent.gap_fields import DECLARED_ABSENT_LABEL, GAP_FIELDS
from app.core.resume_agent.parse_graph import parse_resume_only
from app.core.resume_agent.supplement import (
    apply_rescores,
    merge_supplement,
    rescore_dimensions,
)
from app.core.resume_agent.tools.five_layer_mapper import map_to_five_layers
from app.core.resume_agent.tools.pdf_text_extractor import _extract_pdf_text
from app.domain.models.resume import Resume
from app.domain.models.student_profile import StudentProfile
from app.domain.models.user import User
from app.domain.services.portrait_gate import (
    evaluate,
    flat_scores,
    merge_declared_absent,
)
from app.infrastructure.database import get_db
from app.schemas.portrait import (
    GapField,
    PortraitGap,
    PortraitGapsResponse,
    SupplementRequest,
    SupplementResponse,
)
from app.schemas.resume import ResumeDetailResponse, ResumeStatusResponse, ResumeUploadResponse
from app.utils.advisory_lock import release_parse_lock, try_acquire_parse_lock
from app.utils.file_storage import compute_file_hash, save_upload_file

router = APIRouter()


# ── 结构化错误码（2026-10-26 审计 E）────────────────────────────────────────────
# 笼统的 "Resume parsing failed" 让用户无法判断该"换文件 / 稍后重试 / 改内容"，
# 前端也做不了差异化文案。统一形状 `{code, message}`，HTTP 状态只表达大类。
ERR_INVALID_FILE = "RESUME_INVALID_FILE"
ERR_TOO_LARGE = "RESUME_TOO_LARGE"
ERR_EMPTY_TEXT = "RESUME_EMPTY_TEXT"
ERR_PARSE_FAILED = "RESUME_PARSE_FAILED"
#: 审计 F：抽文本/解析超过上限（畸形 PDF、网关挂住）→ 504，前端提示"稍后重试/换短文件"
ERR_PARSE_TIMEOUT = "RESUME_PARSE_TIMEOUT"
#: 审计 I：上传限流（刷接口会白烧 LLM）
ERR_RATE_LIMITED = "RESUME_RATE_LIMITED"
#: P52：同一份文件正在解析中（并发重复上传）→ 409，等前一次跑完再重传即可复用
ERR_PARSE_IN_PROGRESS = "RESUME_PARSE_IN_PROGRESS"
#: 同一份文件已经解析完成：默认不重复烧 LLM，前端提示已有并让用户决定新增或覆盖
ERR_ALREADY_PARSED = "RESUME_ALREADY_PARSED"
#: force 与 overwrite 同时传：语义冲突，直接 400
ERR_INVALID_OPTION = "RESUME_INVALID_OPTION"


def _resume_error(
    status: int,
    code: str,
    message: str,
    headers: dict[str, str] | None = None,
    extra: dict | None = None,
) -> HTTPException:
    detail: dict = {"code": code, "message": message}
    if extra:
        detail.update(extra)
    return HTTPException(status_code=status, detail=detail, headers=headers)


async def _mark_resume_failed(db: AsyncSession, resume_id: IDPath, message: str) -> None:
    """把失败的解析如实落库（`status=failed` + 原因）。

    为什么先 rollback：解析异常可能发生在事务中间（asyncpg 断连等），
    此时 session 已不可用。回滚后重新取行——行在上一步已经 commit 过，取得到。
    """
    try:
        await db.rollback()
        row = await db.get(Resume, resume_id)
        if row is None:
            return
        row.status = "failed"
        # 截断：异常文本可能很长，且可能带上请求内容（PII），库里只留可定位的摘要
        row.error_message = str(message)[:1000]
        await db.commit()
    except Exception:  # noqa: BLE001 - 记录失败本身再失败，不能盖掉原始错误
        logger.exception("写入简历失败状态也失败了 | resume_id={}", resume_id)


def _parse_health(result: dict) -> str | None:
    """解析结果健康检查（审计 B）：五层非空 **且** 六维至少一维有分。

    不健康 ≠ 接口失败：仍返回 200，但带 `warning` 并落 `status="parsed_blank"`，
    前端提示"换份文件或去补充画像"。这种结果也**不参与 content_hash 复用** ——
    否则一次坏解析会被永久固化，用户重传也修不好（问题总账 N1）。
    """
    five = result.get("five_layers") or {}
    scoring = result.get("dimension_scoring") or {}
    dims = scoring.get("dimensions") if isinstance(scoring, dict) else None
    has_dim = isinstance(dims, dict) and any(
        isinstance(d.get("score"), (int, float)) for d in dims.values() if isinstance(d, dict)
    )
    if five and has_dim:
        return None
    return (
        "简历里没有解析出可用的能力信息（可能是扫描件/纯图片，或内容过少）。"
        "可以换一份可复制文字的 PDF 重传，或在补充面板里手工填写。"
    )


def _safe_unlink_upload(file_path: str, settings_obj) -> None:
    """只删除 upload_dir 下的上传文件；清理失败只记日志，不影响主流程。"""
    try:
        target = Path(file_path).resolve()
        root = Path(settings_obj.upload_dir).resolve()
        if target.is_file() and root in target.parents:
            target.unlink()
    except OSError as exc:  # noqa: BLE001 - 清理旧文件是 best-effort
        logger.warning("清理简历文件失败 | path={} | error={!r}", file_path, exc)


async def _parse_or_reuse(
    *,
    file: UploadFile,
    user_id: int,
    db: AsyncSession,
    file_bytes: bytes,
    content_hash: str,
    settings_obj,
    force: bool = False,
    overwrite: bool = False,
) -> ResumeUploadResponse:
    """同一份文件：已解析过默认提示已有；用户可选择新增一条或覆盖已有记录。

    - 默认（force=False, overwrite=False）：命中已解析记录 → 409 `RESUME_ALREADY_PARSED`；
    - `force=True`：跳过查重，落新文件、重新解析、新增一条 Resume 记录（旧记录保留）；
    - `overwrite=True`：命中已解析记录时原地覆盖（复用原 resume_id）。解析失败时
      保留旧记录不动，只有解析成功后才替换文件/原文/parsed_data，并清理旧文件。

    ⚠️ **调用方必须持有 P52 advisory lock**（`try_acquire_parse_lock`）：
    这里的"查重 → 落库"窗口需要互斥，否则并发会双双查不到、双双解析
    （双倍 LLM 花费 + 两条重复记录）。
    """
    existing = (
        await db.execute(
            select(Resume)
            .where(
                Resume.user_id == user_id,
                Resume.content_hash == content_hash,
                Resume.status == "parsed",
            )
            .order_by(desc(Resume.created_at))
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None and not force and not overwrite:
        logger.info(
            "重复上传同一份简历，提示已有 | user_id={} | resume_id={} | hash={}",
            user_id,
            existing.id,
            content_hash[:12],
        )
        raise _resume_error(
            409,
            ERR_ALREADY_PARSED,
            "这份简历已经解析过了，已保留在「我的简历」中；可以保留原记录、新增一条，或覆盖已有记录。",
            extra={"resume_id": existing.id},
        )

    is_overwrite = existing is not None and overwrite

    # `save_upload_file` 会重算一次 sha256（与入参相同）；这里只取路径，不覆盖锁的 key 依据。
    file_path, _stored_hash = save_upload_file(file_bytes, user_id, file.filename)

    # 空文本闸门（审计 C）：扫描件/纯图片 PDF 抽不出字 —— 直接拒绝，不进 LLM。
    # 抽文本放线程里（审计 D）：pdfplumber 是同步阻塞调用，直接 await 会卡住事件循环。
    # 超时（审计 F）：畸形 PDF 可能让 pdfplumber 卡很久；超时只放弃**等待**（线程会跑完）。
    try:
        extracted = await asyncio.wait_for(
            asyncio.to_thread(_extract_pdf_text, file_path),
            timeout=settings_obj.resume_extract_timeout_seconds,
        )
    except asyncio.TimeoutError:
        if is_overwrite:
            _safe_unlink_upload(file_path, settings_obj)
        logger.warning(
            "简历抽文本超时 | user_id={} | file={} | limit={}s",
            user_id,
            file.filename,
            settings_obj.resume_extract_timeout_seconds,
        )
        raise _resume_error(
            504,
            ERR_PARSE_TIMEOUT,
            "这份 PDF 解析太慢（可能是异常文件）。请换一份重新上传。",
        ) from None
    except Exception as exc:  # noqa: BLE001
        # 审计（2026-11-22 靶场 M-3.1）：pdfplumber 对截断/伪造 PDF 抛
        # PdfminerException / PDFSyntaxError，此前未捕获 → 500。
        # 这是**客户端文件**的问题，必须映射成 4xx，且不能把堆栈回给前端。
        if is_overwrite:
            _safe_unlink_upload(file_path, settings_obj)
        logger.warning(
            "简历文件损坏，抽文本失败 | user_id={} | file={} | error={!r}",
            user_id,
            file.filename,
            exc,
        )
        raise _resume_error(
            422, ERR_INVALID_FILE, "这份 PDF 已损坏或不完整，请重新导出后再上传"
        ) from None
    if not str(extracted.get("raw_text") or "").strip():
        if is_overwrite:
            _safe_unlink_upload(file_path, settings_obj)
        logger.warning("简历无文本层，拒绝解析 | user_id={} | file={}", user_id, file.filename)
        raise _resume_error(
            422,
            ERR_EMPTY_TEXT,
            "这份 PDF 没有文本层（可能是扫描件或纯图片）。请换一份可复制文字的 PDF 重新上传。",
        )

    if is_overwrite:
        # 覆盖模式：不新建行、不提前改旧行；等解析成功后再一次性替换
        resume = existing
        resume_id = resume.id
    else:
        resume = Resume(
            user_id=user_id,
            file_name=file.filename,
            file_path=file_path,
            file_size=len(file_bytes),
            content_hash=content_hash,
            status="uploaded",
            # 审计 H：抽到的原文顺手落库（已经抽过一次，零额外成本）——
            # 否则"当时到底抽到了什么"无从复盘，重解析也无从下手。
            raw_text=extracted.get("raw_text"),
            page_count=extracted.get("page_count"),
        )
        db.add(resume)
        # 先提交：解析可能失败/超时，失败状态要能写回**已存在**的行（审计 F/A）。
        # 原来的 `flush()` 在 rollback 后行就没了，`status="failed"` 实际落不了库。
        await db.commit()
        await db.refresh(resume)
        resume_id = resume.id

    try:
        # 审计 D：文本已抽好 → 图里跳过抽取节点，不再同步跑 pdfplumber
        # 审计 F：LLM 超时上限。网关挂住时不能无限占 worker，也不能让前端干等到反代超时。
        # C 方案：`resume_scoring_mode` 决定 split（默认）/single 两条链路。
        result = await asyncio.wait_for(
            parse_resume_only(
                file_path,
                resume_id,
                raw_text=extracted.get("raw_text") or "",
                page_count=extracted.get("page_count") or 0,
                truncated=bool(extracted.get("truncated")),
                scoring_mode=settings_obj.resume_scoring_mode,
            ),
            timeout=settings_obj.resume_parse_timeout_seconds,
        )
    except asyncio.TimeoutError:
        if is_overwrite:
            _safe_unlink_upload(file_path, settings_obj)
            logger.warning("覆盖解析超时，保留原记录 | id={}", resume_id)
            raise _resume_error(
                504,
                ERR_PARSE_TIMEOUT,
                "解析超时，已保留原有简历记录。可以重试，或换一份页数更少的简历",
            ) from None
        await _mark_resume_failed(
            db, resume_id, f"解析超时（>{settings_obj.resume_parse_timeout_seconds}s）"
        )
        logger.warning("Resume parse timeout | id={}", resume_id)
        raise _resume_error(
            504,
            ERR_PARSE_TIMEOUT,
            "解析超时（已为你保留本次记录）。可以重试，或换一份页数更少的简历",
        ) from None
    except Exception as exc:
        if is_overwrite:
            _safe_unlink_upload(file_path, settings_obj)
            logger.error("覆盖解析失败，保留原记录 | id={} | error={}", resume_id, exc)
            raise _resume_error(
                502,
                ERR_PARSE_FAILED,
                "解析服务暂时不可用，已保留原有简历记录；请稍后重试；文件本身可能也有问题",
            ) from None
        await _mark_resume_failed(db, resume_id, exc)
        logger.error("Resume parse failed | id={} | error={}", resume_id, exc)
        raise _resume_error(
            502, ERR_PARSE_FAILED, "解析服务暂时不可用，请稍后重试；文件本身可能也有问题"
        ) from None

    parsed_data = result["parsed_resume"] if result.get("parsed_resume") else {}
    # 审计 B：不健康不装成成功 —— 状态如实、带 warning，并禁止后续 content_hash 复用。
    # C 方案（S10）：健康警告（没抽到内容）与"部分维未评分"分开：
    # - 健康检查不过 → parsed_blank；
    # - 健康但个别维没分/失败 → parsed + 汇总 warning（引导去补充面板，不 5xx）。
    health_warning = _parse_health(result)
    extra_warnings = [str(item) for item in (result.get("warnings") or []) if str(item).strip()]
    warning = health_warning or ("；".join(extra_warnings) if extra_warnings else None)
    new_status = "parsed_blank" if health_warning else "parsed"

    if is_overwrite:
        old_path = resume.file_path
        resume.file_name = file.filename or resume.file_name
        resume.file_path = file_path
        resume.file_size = len(file_bytes)
        resume.content_hash = content_hash
        resume.raw_text = extracted.get("raw_text")
        resume.page_count = extracted.get("page_count")
        resume.parsed_data = parsed_data
        resume.supplement_json = None
        resume.status = new_status
        resume.error_message = None
        await db.commit()
        # 解析成功并提交后再删旧文件，避免覆盖失败时旧记录指向不存在的文件
        if old_path and old_path != file_path:
            _safe_unlink_upload(old_path, settings_obj)
    else:
        resume.parsed_data = parsed_data
        resume.status = new_status
        await db.commit()
    return ResumeUploadResponse(
        resume_id=resume.id,
        status=resume.status,
        five_layers=result.get("five_layers"),
        dimension_scoring=result.get("dimension_scoring"),
        rubric_version=RUBRIC_VERSION,
        warning=warning,
        evidence_pool=result.get("evidence_pool") or [],
        scoring_meta=result.get("scoring_meta"),
    )


@router.post("/upload", status_code=200, response_model=ResumeUploadResponse)
async def upload_resume(
    file: UploadFile = File(...),
    force: bool = Form(False),
    overwrite: bool = Form(False),
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    settings_obj = get_settings()
    # 注意：`_parse_or_reuse` 失败路径会 `db.rollback()`，会把 `current_user` 标记过期；
    # 之后再访问 `current_user.id` 会触发**同步懒加载**（在 async 上下文外 → MissingGreenlet）。
    # 所以入口先取出 id，后续一律用这个纯整数（2026-11-17 实测踩过）。
    user_id = current_user.id

    if force and overwrite:
        raise _resume_error(400, ERR_INVALID_OPTION, "force 和 overwrite 不能同时使用")

    # 审计 I：先限流再干活。一次上传 = 抽文本 + 一次 LLM（30–40s、真金白银），
    # 不挡的话刷接口就能把额度和 worker 全占满。失败请求也计数（见 rate_limit 注释）。
    retry_after = check_resume_upload(user_id)
    if retry_after is not None:
        raise _resume_error(
            429,
            ERR_RATE_LIMITED,
            f"上传太频繁（每 {int(settings_obj.resume_upload_rate_window_seconds)} 秒最多 "
            f"{settings_obj.resume_upload_rate_limit} 次），请 {int(retry_after) + 1} 秒后再试",
            headers={"Retry-After": str(int(retry_after) + 1)},
        )

    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise _resume_error(400, ERR_INVALID_FILE, "只支持 PDF 文件")

    file_bytes = await file.read()

    if len(file_bytes) > settings_obj.max_upload_size_bytes:
        raise _resume_error(
            400,
            ERR_TOO_LARGE,
            f"文件太大（上限 {settings_obj.max_upload_size_mb}MB），请压缩后重传",
        )

    if not file_bytes[:5].startswith(b"%PDF"):
        raise _resume_error(400, ERR_INVALID_FILE, "这个文件不是有效的 PDF（疑似改了后缀）")

    content_hash = compute_file_hash(file_bytes)
    lock = await try_acquire_parse_lock(user_id, content_hash)
    if lock is None:
        # P52：同一份文件正在被解析（双击 / 前端超时重试 / 网关重放）→ 不再开第二份 LLM 调用。
        # 用 409 而不是静默排队：解析要 10–40s，前端等不起；前一次跑完后重传会命中
        # content_hash 复用，零 LLM 成本。
        logger.info(
            "同文件正在解析中，拒绝并发重复解析 | user_id={} | hash={}",
            user_id,
            content_hash[:12],
        )
        raise _resume_error(
            409,
            ERR_PARSE_IN_PROGRESS,
            "同一份简历正在解析中，请等待 1–3 分钟后再试；完成后重传可选择使用已有结果、新增或覆盖",
            headers={"Retry-After": "60"},
        )
    try:
        return await _parse_or_reuse(
            file=file,
            user_id=user_id,
            db=db,
            file_bytes=file_bytes,
            content_hash=content_hash,
            settings_obj=settings_obj,
            force=force,
            overwrite=overwrite,
        )
    finally:
        await release_parse_lock(lock, user_id, content_hash)


@router.get("/latest", response_model=ResumeStatusResponse)
async def get_latest_resume(
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(Resume)
        .where(Resume.user_id == current_user.id)
        .order_by(desc(Resume.created_at))
        .limit(1)
    )
    result = await db.execute(stmt)
    resume = result.scalar_one_or_none()
    if resume is None:
        raise HTTPException(status_code=404, detail="No resume found")
    return ResumeStatusResponse(
        resume_id=resume.id,
        status=resume.status,
        error_message=resume.error_message,
        created_at=resume.created_at,
        updated_at=resume.updated_at,
    )


@router.get("/{resume_id}", response_model=ResumeDetailResponse)
async def get_resume_detail(
    resume_id: IDPath,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    resume = await db.get(Resume, resume_id)
    if resume is None or resume.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Resume not found")
    return ResumeDetailResponse(
        resume_id=resume.id,
        file_name=resume.file_name,
        status=resume.status,
        page_count=resume.page_count,
        parsed_data=resume.parsed_data,
        error_message=resume.error_message,
        created_at=resume.created_at,
        updated_at=resume.updated_at,
    )


@router.get("/{resume_id}/radar")
async def get_resume_radar(
    resume_id: IDPath,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    from app.core.resume_agent.visualization import build_radar_option

    resume = await db.get(Resume, resume_id)
    if resume is None or resume.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="Resume not found")

    dimension_scoring = (resume.parsed_data or {}).get("dimension_scoring")
    return build_radar_option(dimension_scoring)


# ── 缺失维度：查询 + 补充（Step 13，2026-10-26）────────────────────────────────
#
# 用户拍板：六维缺哪一维，就把**那一维该填的内容**返回给用户填（不是自评分数），
# 并且提供"暂时没有"的勾选项（枚举回答，避免自由文本产生歧义）。
# 重评分只补缺失维（方案 B）：已有分数不动，避免整份重解析覆盖用户编辑。


async def _load_owned_resume(resume_id: IDPath, user: User, db: AsyncSession) -> Resume:
    resume = await db.get(Resume, resume_id)
    if resume is None or resume.user_id != user.id:
        raise HTTPException(status_code=404, detail="Resume not found")
    return resume


async def _load_profile(resume_user_id: int, db: AsyncSession) -> StudentProfile | None:
    return (
        await db.execute(
            select(StudentProfile).where(StudentProfile.user_id == resume_user_id)
        )
    ).scalar_one_or_none()


def _status_of(resume: Resume, absent: list[str]):
    """把「简历的评分」+「表单里的声明」拼成闸门输入。

    声明记在 `student_profiles.resume_form.portrait_absent`（前端 PUT /profile 写入），
    评分记在 `resumes.parsed_data.dimension_scoring`（解析/重评产出）。
    """
    return evaluate(
        {
            "dimension_scoring": (resume.parsed_data or {}).get("dimension_scoring"),
            "portrait_absent": absent,
        }
    )


def _gaps_payload(resume: Resume, absent: list[str]) -> PortraitGapsResponse:
    status = _status_of(resume, absent)
    gaps = [
        PortraitGap(
            dimension=dim,
            layer=GAP_FIELDS[dim]["layer"],
            hint=GAP_FIELDS[dim]["hint"],
            fields=[GapField(**field) for field in GAP_FIELDS[dim]["fields"]],
            declared_absent_label=DECLARED_ABSENT_LABEL,
        )
        for dim in status.missing
    ]
    return PortraitGapsResponse(
        resume_id=resume.id,
        complete=status.complete,
        blank=status.blank,
        scored=status.scored,
        declared_absent=status.declared_absent,
        missing=gaps,
        rubric_version=RUBRIC_VERSION,
    )


@router.get("/{resume_id}/portrait-gaps", response_model=PortraitGapsResponse)
async def get_portrait_gaps(
    resume_id: IDPath,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    """返回这份简历还缺哪些维度、每一维要用户填什么。"""
    resume = await _load_owned_resume(resume_id, current_user, db)
    profile = await _load_profile(current_user.id, db)
    form = dict(profile.resume_form or {}) if profile else {}
    return _gaps_payload(resume, [str(d) for d in (form.get("portrait_absent") or [])])


@router.post("/{resume_id}/supplement", response_model=SupplementResponse)
async def supplement_portrait(
    resume_id: IDPath,
    body: SupplementRequest,
    current_user: User = Depends(require_auth),
    db: AsyncSession = Depends(get_db),
):
    """提交补充：填内容 → 只重评这些维；勾"暂时没有" → 记进表单声明。

    - 用户填的内容**不进 `parsed_data`**（那是模型原始输出），合并后的副本用于重评；
    - `supplement_json` 记录每一轮：填了什么、重评前后分数（可审计）；
    - 重评失败的维度（模型说"没证据"）仍留在 missing 里，用户可以再选"暂时没有"；
    - **LLM 故障不吞用户输入**（审计 J）：用户填的内容先入审计记录，返回 200 + warning，
      该维仍是 missing，可重试 —— 而不是让一次网关抖动把一大段材料全变成 500。
    """
    resume = await _load_owned_resume(resume_id, current_user, db)
    profile = await _load_profile(current_user.id, db)
    form = dict(profile.resume_form or {}) if profile else {}

    status_before = _status_of(resume, [str(d) for d in (form.get("portrait_absent") or [])])
    provided = {
        str(dim): payload
        for dim, payload in (body.items or {}).items()
        if isinstance(payload, dict) and payload
    }
    target = [dim for dim in status_before.missing if dim in provided]

    rescored: list[str] = []
    warning: str | None = None
    if target:
        merged = merge_supplement(dict(resume.parsed_data or {}), provided)
        try:
            scores = await rescore_dimensions(target, merged, provided)
        except Exception:  # noqa: BLE001 - 审计 J：网关/超时/解析异常都不能吞掉用户输入
            logger.exception(
                "补充重评失败，保留用户输入待重试 | resume_id={} | dims={}", resume_id, target
            )
            warning = "补充内容已保存，但评分服务暂时不可用，该维度仍然缺；请稍后重试"
        else:
            resume.parsed_data = apply_rescores(merged, scores)
            rescored = [dim for dim in target if scores.get(dim)]

    # "暂时没有" → 写进表单（草稿），快照闸门据此认为该维已处理。
    # 审计 K：本轮**被重评**的维度忽略声明（用户既填了内容又勾"没有"时，内容优先），
    # 否则库里会同时留下"有分"和"声明没有"，数据自相矛盾。
    requested_absent = [dim for dim in body.declared_absent if dim in GAP_FIELDS]
    new_absent = [dim for dim in requested_absent if dim not in target]
    ignored_absent = [dim for dim in requested_absent if dim in target]
    if new_absent:
        form = merge_declared_absent(form, new_absent)
        if profile is None:
            profile = StudentProfile(user_id=current_user.id)
            db.add(profile)
        profile.resume_form = form

    history = dict(resume.supplement_json or {})
    rounds = list(history.get("rounds") or [])
    rounds.append(
        {
            "at": datetime.now().isoformat(timespec="seconds"),
            "items": provided,
            "declared_absent": new_absent,
            "ignored_declared_absent": ignored_absent,
            "rescored": rescored,
            "warning": warning,
            "scores_before": status_before.scored,
            "scores_after": flat_scores(
                {"dimension_scoring": (resume.parsed_data or {}).get("dimension_scoring")}
            ),
        }
    )
    history["rounds"] = rounds
    resume.supplement_json = history
    await db.commit()
    await db.refresh(resume)

    payload = _gaps_payload(resume, [str(d) for d in (form.get("portrait_absent") or [])])
    five_layers = None
    try:
        from app.core.resume_agent.schemas import ParsedResume

        five_layers = map_to_five_layers(ParsedResume.model_validate(resume.parsed_data or {}))
    except Exception:  # noqa: BLE001 - 形状不合法时只回评分，不炸接口
        logger.warning("补充后五层映射失败 | resume_id={}", resume.id)

    return SupplementResponse(
        **payload.model_dump(),
        five_layers=five_layers,
        dimension_scoring=(resume.parsed_data or {}).get("dimension_scoring"),
        rescored=rescored,
        warning=warning,
        ignored_declared_absent=ignored_absent,
    )
