from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from agent.client import resolve_gemini_api_keys
from backend.app.core.config import settings, validate_production_config
from backend.app.core.errors import ApiError, api_error_handler, unhandled_exception_handler
from backend.app.core.security import SecurityShieldMiddleware
from backend.app.routers import (
    agent_chat,
    auth,
    documents,
    export,
    household,
    jobs,
    report,
    settings as settings_router,
    telegram,
    transactions,
    tts,
)
from backend.app.services.jobs import job_runner
from backend.app.services.telegram_bot import telegram_bot_service

# Prevent httpx from logging full Telegram bot URLs containing TELEGRAM_BOT_TOKEN at INFO level
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if not os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        validate_production_config()
    await telegram_bot_service.start()
    try:
        yield
    finally:
        await telegram_bot_service.stop()
        await job_runner.shutdown()


app = FastAPI(
    title="Keiki — Trợ lý AI Kế toán Đa nền tảng cho Doanh nghiệp SME & Hộ Kinh Doanh",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None if settings.is_cloud_run else "/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(SecurityShieldMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_origin_regex=None,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "Accept"],
)

async def validation_exception_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = exc.errors()
    first_msg = "Dữ liệu gửi lên không hợp lệ. Vui lòng kiểm tra lại các trường nhập liệu."
    if errors:
        e0 = errors[0]
        loc = ".".join(str(p) for p in e0.get("loc", []) if p != "body")
        raw_msg = str(e0.get("msg") or "").strip()
        if raw_msg:
            first_msg = f"Trường '{loc}' không hợp lệ: {raw_msg}" if loc else raw_msg
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": first_msg,
            },
            "detail": errors,
        },
    )


app.add_exception_handler(ApiError, api_error_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(Exception, unhandled_exception_handler)

app.include_router(auth.router)
app.include_router(household.router)
app.include_router(settings_router.router)
app.include_router(documents.router)
app.include_router(jobs.router)
app.include_router(transactions.router)
app.include_router(report.router)
app.include_router(export.router)
app.include_router(tts.router)
app.include_router(agent_chat.router)
app.include_router(telegram.router)


@app.get("/api/health")
async def health_check() -> dict[str, object]:
    active_keys = resolve_gemini_api_keys(settings.gemini_api_key)
    return {
        "status": "ok",
        "service": "keiki",
        "gemini_configured": bool(active_keys),
        "telegram_configured": telegram_bot_service.is_configured,
        "telegram_bot_running": telegram_bot_service.is_running,
        "telegram_bot_username": telegram_bot_service.bot_username if telegram_bot_service.is_configured else "",
        "model": settings.gemini_model,
        "security_shield": "active",
    }


STATIC_DIR = Path(__file__).resolve().parent.parent.parent / "static"
if STATIC_DIR.exists():
    assets_dir = STATIC_DIR / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise ApiError(
                status_code=404,
                code="NOT_FOUND",
                message="Không tìm thấy API endpoint yêu cầu.",
            )
        base_resolved = STATIC_DIR.resolve()
        candidate = (STATIC_DIR / full_path).resolve()
        if full_path and base_resolved in candidate.parents and candidate.exists() and candidate.is_file():
            return FileResponse(str(candidate))
        index_path = STATIC_DIR / "index.html"
        if index_path.is_file():
            return FileResponse(str(index_path))
        return {"service": "keiki", "status": "ok", "detail": "Frontend build missing static/index.html"}
