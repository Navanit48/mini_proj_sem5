"""
AidFlow AI - FastAPI Application Entry Point
"""

import asyncio
import httpx
from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import logging
from app.runtime import ApiTelemetry, DocumentAdmission, latency, start_tracing
from app.dependencies import require_admin
from app.security import HttpSecurity, origin

from app.config import get_settings
from app.routers import (
    analytics,
    applications,
    assistant,
    auth,
    checklist,
    documents,
    eligibility,
    gmail,
    notifications,
    schemes,
    webhooks,
)

from app.services.gmail_worker import start_worker

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events."""
    # Startup
    settings = get_settings()
    logger.info("%s v%s starting", settings.APP_NAME, settings.APP_VERSION)
    start_tracing()
    stop, thread = start_worker(settings)
    try:
        yield
    finally:
        stop.set()
        if thread.is_alive():
            await asyncio.to_thread(thread.join, 35)
    # Shutdown
    logger.info("%s shutting down", settings.APP_NAME)


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="AI-powered GovTech platform for discovering government welfare schemes",
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, error):
        # Missing fields can make the default handler echo the entire request body.
        details = [
            {key: issue[key] for key in ("loc", "msg", "type") if key in issue}
            for issue in error.errors()[:20]
        ]
        return JSONResponse(status_code=422, content={"detail": details})

    @app.exception_handler(httpx.TransportError)
    async def upstream_unavailable(_request, _error):
        return JSONResponse(status_code=503, content={"detail": "Upstream service unavailable. Please retry."})

    app.add_middleware(DocumentAdmission)
    app.add_middleware(ApiTelemetry)

    @app.get("/api/v1/admin/latency")
    def read_latency(admin=Depends(require_admin)):
        return latency()

    # ─── CORS Middleware ───
    cors_origins = [origin(item.strip()) for item in settings.CORS_ORIGINS.split(",") if item.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Retry-After", "X-Request-ID"],
    )
    app.add_middleware(
        HttpSecurity, origins=cors_origins, supabase_url=settings.SUPABASE_URL,
        upload_mb=settings.MAX_UPLOAD_SIZE_MB,
    )

    # ─── Register Routers ───
    api_prefix = "/api/v1"
    app.include_router(gmail.router, prefix=f"{api_prefix}/gmail", tags=["Gmail tracking"])
    app.include_router(auth.router, prefix=f"{api_prefix}/auth", tags=["Authentication"])
    app.include_router(schemes.router, prefix=f"{api_prefix}/schemes", tags=["Schemes"])
    app.include_router(eligibility.router, prefix=f"{api_prefix}/eligibility", tags=["Eligibility"])
    app.include_router(documents.router, prefix=f"{api_prefix}/documents", tags=["Documents"])
    app.include_router(checklist.router, prefix=f"{api_prefix}/checklists", tags=["Checklists"])
    app.include_router(analytics.router, prefix=f"{api_prefix}/analytics", tags=["Analytics"])
    app.include_router(notifications.router, prefix=f"{api_prefix}/notifications", tags=["Notifications"])
    app.include_router(webhooks.router, prefix=f"{api_prefix}/webhooks", tags=["Webhooks"])
    app.include_router(assistant.router, prefix=f"{api_prefix}/assistant", tags=["Assistant"])
    app.include_router(applications.router, prefix=f"{api_prefix}/applications", tags=["Applications"])

    # ─── Health Check ───
    @app.get("/health", tags=["Health"])
    async def health_check():
        return {
            "status": "healthy",
            "app": settings.APP_NAME,
            "version": settings.APP_VERSION,
        }

    return app


app = create_app()
