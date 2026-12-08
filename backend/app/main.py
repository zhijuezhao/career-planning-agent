from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

from app.config import get_settings

#: 安全整改 F7：非上传请求的 JSON 体积上限（1MB）。
MAX_JSON_BODY = 1 * 1024 * 1024


def create_app() -> FastAPI:
    settings = get_settings()

    from app.infrastructure.logging import setup_logging
    setup_logging()

    from app.infrastructure.langsmith import setup_langsmith
    setup_langsmith()

    app = FastAPI(
        title="Career Planning Agent API",
        description="AI-driven career planning platform for college students",
        version="0.1.0",
        docs_url="/docs" if settings.is_development else None,
        redoc_url="/redoc" if settings.is_development else None,
        # 安全整改 F2：生产同时关闭 openapi（否则端点/字段/管理路由全暴露）
        openapi_url="/openapi.json" if settings.is_development else None,
    )

    app.add_middleware(
        CORSMiddleware,
        # 开发默认来源 + `CORS_ORIGINS`（此前硬编码 localhost，配置里的域名永远不生效）
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        logger.info("{} {} | client={}", request.method, request.url.path, request.client.host)
        response = await call_next(request)
        logger.info("{} {} | status={}", request.method, request.url.path, response.status_code)
        return response

    # 安全整改 F7：非上传请求的 JSON 体积闸门（1MB）。
    # 上传（简历 PDF）与 admin 导入走各自上限；其余 JSON 端点禁止 10MB 单字段。

    @app.middleware("http")
    async def limit_body_size(request: Request, call_next):
        path = request.url.path
        if path.endswith("/resume/upload") or path.startswith("/api/v1/admin/import"):
            return await call_next(request)
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > MAX_JSON_BODY:
            return JSONResponse(status_code=413, content={"detail": "请求体过大（上限 1MB）"})
        return await call_next(request)

    # 安全整改 F9：应用层安全响应头（不依赖 nginx）。
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        # /docs、/redoc 在开发态要加载 CDN 资源；生产态纯 API 用最严 CSP。
        if settings.is_development:
            # Swagger UI / ReDoc 页面自带内联 <script>，JS/CSS 取自 jsDelivr，
            # favicon 取自 fastapi.tiangolo.com —— 三者缺一个页面就打不开。
            # 只对这三个文档路由放宽；其余 API 响应仍用严格版本（最小权限）。
            if request.url.path in ("/docs", "/redoc", "/openapi.json"):
                response.headers.setdefault(
                    "Content-Security-Policy",
                    "default-src 'self' https://cdn.jsdelivr.net https://fastapi.tiangolo.com "
                    "'unsafe-inline' data:; frame-ancestors 'none'",
                )
            else:
                response.headers.setdefault(
                    "Content-Security-Policy",
                    "default-src 'self' https://cdn.jsdelivr.net; frame-ancestors 'none'",
                )
        else:
            response.headers.setdefault(
                "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
            )
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
        return response

    # 安全整改 F5：DB 类型越界（典型 bigint 溢出）→ 422，而不是 500。
    from asyncpg.exceptions import DataError as AsyncpgDataError

    @app.exception_handler(AsyncpgDataError)
    async def on_db_data_error(request: Request, exc: AsyncpgDataError):
        logger.warning("DB DataError | path={} | error={}", request.url.path, exc)
        return JSONResponse(status_code=422, content={"detail": "参数超出允许范围"})

    from app.api.v1 import router as api_v1_router
    app.include_router(api_v1_router, prefix="/api/v1")

    @app.get("/health")
    async def health_check():
        return {"status": "ok", "app": settings.app_name, "env": settings.app_env}

    # Scheduler lifespan
    from app.core.job_agent.scheduler.adaptive_scheduler import AdaptiveScheduler
    from app.core.job_agent.scheduler.source_registry import SourceRegistry

    scheduler = AdaptiveScheduler(registry=SourceRegistry())

    @app.on_event("startup")
    async def start_scheduler():
        scheduler.start()
        logger.info("Scheduler started on application startup")

    @app.on_event("shutdown")
    async def stop_scheduler():
        scheduler.shutdown()
        logger.info("Scheduler shutdown on application shutdown")

    @app.on_event("startup")
    async def recover_agent_tasks():
        """F0：把上次进程崩溃遗留的 running 任务标失败，避免永远转圈。"""
        from app.domain.services.agent_task_service import recover_stale_tasks
        from app.infrastructure.database import async_session_factory

        try:
            async with async_session_factory() as session:
                await recover_stale_tasks(
                    stale_after_s=settings.agent_task_stale_after_s,
                    session=session,
                )
        except Exception as exc:  # noqa: BLE001 - 表未迁移时不能阻塞启动
            logger.warning("Agent stale task recovery skipped | error={}", exc)

    @app.on_event("startup")
    async def start_automation_scheduler():
        """行业自动化调度：每 60s 检查到期配置，PG 锁保证多 worker 只跑一次。"""
        import asyncio

        from app.domain.services.automation_service import run_due_schedules

        async def loop():
            await asyncio.sleep(15)
            while True:
                try:
                    await run_due_schedules()
                except Exception as exc:  # noqa: BLE001 - 调度失败不能拖垮 API
                    logger.warning("Automation scheduler tick failed | error={}", exc)
                await asyncio.sleep(60)

        app.state.automation_scheduler_task = asyncio.create_task(loop())

    @app.on_event("shutdown")
    async def stop_automation_scheduler():
        task = getattr(app.state, "automation_scheduler_task", None)
        if task is not None:
            task.cancel()

    @app.on_event("startup")
    async def warm_llm_registry():
        """预热模型配置快照（B2-1）。

        DB 里没有配置时快照为空 → 网关继续用 env（行为不变）；
        预热失败只告警不阻塞启动，避免数据库暂时不可用导致整个服务起不来。
        """
        from app.core.llm.registry import reload_registry
        from app.infrastructure.database import async_session_factory

        try:
            async with async_session_factory() as session:
                await reload_registry(session)
        except Exception as exc:  # noqa: BLE001
            logger.warning("模型配置快照预热失败，沿用 env 配置 | error={}", exc)

    # Expose scheduler on app.state for access from routes
    app.state.scheduler = scheduler

    logger.info(
        "Application created | env={} | debug={} | jwt_key_fp={}",
        settings.app_env,
        settings.is_development,
        settings.jwt_secret_fingerprint,
    )
    if settings.is_development and settings.jwt_secret_looks_weak:
        logger.error(
            "JWT_SECRET_KEY 在 development 下看起来仍是占位/弱密钥（指纹 {}），"
            "本地实例可被离线伪造 admin token；请换成 64 位随机值。",
            settings.jwt_secret_fingerprint,
        )

    return app


app = create_app()
