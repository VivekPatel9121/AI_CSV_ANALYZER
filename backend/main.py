"""FastAPI application entry point.

Run with:
    uvicorn backend.main:app --reload

The root URL serves the frontend (index.html). Static assets are served
from the /static mount. SQLite initializes automatically on startup.
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import settings
from backend.database.database import SessionLocal, init_db
from backend.utils.logging import get_logger, setup_logging
from backend.utils.security import auth_rate_limiter, is_loopback_address, rate_limiter, verify_app_access_token

setup_logging()
logger = get_logger("main")

APP_VERSION = "1.0.0"


def _warn_if_development_host_exposed() -> None:
    host = os.getenv("HOST", "127.0.0.1").strip()
    if settings.app_env.lower() == "development" and host.lower() != "localhost" and not is_loopback_address(host):
        logger.warning("APP_ENV=development is bound to non-loopback HOST=%s", host)


def create_app() -> FastAPI:
    """Application factory."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _warn_if_development_host_exposed()
        init_db()
        async def cleanup_expired_guests() -> None:
            while True:
                await asyncio.sleep(900)
                from backend.utils.auth import purge_expired_guest_users

                with SessionLocal() as db:
                    purge_expired_guest_users(db)

        guest_cleanup_task = asyncio.create_task(cleanup_expired_guests())
        logger.info("AI CSV Analyzer started (env=%s, model=%s, fallback=%s)", settings.app_env, settings.groq_model, settings.groq_fallback_model)
        try:
            yield
        finally:
            guest_cleanup_task.cancel()
            try:
                await guest_cleanup_task
            except asyncio.CancelledError:
                pass
            rate_limiter.reset()
            auth_rate_limiter.reset()
            logger.info("AI CSV Analyzer shutdown complete")

    app = FastAPI(
        title="AI CSV Analyzer API",
        description="Upload CSV files, analyze data, visualize results, and chat with an AI data analyst.",
        version=APP_VERSION,
        lifespan=lifespan,
        docs_url="/docs" if settings.debug else None,
        redoc_url="/redoc" if settings.debug else None,
    )

    # --- CORS ------------------------------------------------------------ #
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # --- Security headers ------------------------------------------------ #
    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # noqa: ANN001
        path = request.url.path
        public_auth_paths = {
            "/api/auth/register",
            "/api/auth/guest",
            "/api/auth/login",
            "/api/auth/admin/login",
            "/api/health",
        }
        if settings.auth_required and path.startswith("/api/") and path not in public_auth_paths and request.method != "OPTIONS":
            from backend.database import repositories as repo
            from backend.database.models import Dataset, Report, ChatSession
            from backend.utils.auth import get_current_user, require_admin
            import re

            with SessionLocal() as db:
                try:
                    user = get_current_user(db, request)
                    if path.startswith("/api/admin/"):
                        user = require_admin(db, request)
                    request.state.user_id = user.id
                    request.state.user_role = user.role
                    dataset_match = re.match(r"^/api/datasets/(\d+)(?:/|$)", path)
                    if dataset_match:
                        dataset = db.get(Dataset, int(dataset_match.group(1)))
                        if dataset is None or (user.role != "ADMIN" and dataset.owner_id != user.id):
                            return JSONResponse(status_code=404, content={"success": False, "error": {"code": "NOT_FOUND", "message": "Dataset not found."}})
                    report_match = re.match(r"^/api/reports/download/(\d+)$", path)
                    if report_match:
                        try:
                            report = repo.get_report(db, int(report_match.group(1)))
                        except repo.NotFoundError:
                            return JSONResponse(status_code=404, content={"success": False, "error": {"code": "NOT_FOUND", "message": "Report not found."}})
                        dataset = db.get(Dataset, report.dataset_id)
                        if dataset is None or (user.role != "ADMIN" and dataset.owner_id != user.id):
                            return JSONResponse(status_code=404, content={"success": False, "error": {"code": "NOT_FOUND", "message": "Report not found."}})
                    chat_match = re.match(r"^/api/chat/(\d+)$", path)
                    if chat_match:
                        chat_session = db.get(ChatSession, int(chat_match.group(1)))
                        dataset = db.get(Dataset, chat_session.dataset_id) if chat_session else None
                        if dataset is None or (user.role != "ADMIN" and dataset.owner_id != user.id):
                            return JSONResponse(status_code=404, content={"success": False, "error": {"code": "NOT_FOUND", "message": "Chat session not found."}})
                except HTTPException as exc:
                    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "AUTH_REQUIRED", "message": str(exc.detail)}
                    return JSONResponse(status_code=exc.status_code, content={"success": False, "error": detail})

        if request.method != "OPTIONS" and path.startswith("/api/") and path != "/api/health":
            if not settings.app_access_token:
                client_host = request.client.host if request.client else None
                if settings.is_production or not is_loopback_address(client_host):
                    return JSONResponse(
                        status_code=503,
                        content={
                            "success": False,
                            "error": {
                                "code": "ACCESS_TOKEN_NOT_CONFIGURED",
                                "message": "The application access token is not configured.",
                            },
                        },
                    )
            elif not verify_app_access_token(request.headers.get("X-App-Access-Token")):
                return JSONResponse(
                    status_code=401,
                    content={
                        "success": False,
                        "error": {
                            "code": "APP_ACCESS_REQUIRED",
                            "message": "Enter the workspace access token to continue.",
                        },
                    },
                )

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        if not settings.debug:
            response.headers["X-XSS-Protection"] = "1; mode=block"
        return response

    # --- Routers --------------------------------------------------------- #
    from backend.api import admin, analysis, auth, chat, cleaning, datasets, health, reports

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(cleaning.router)
    app.include_router(datasets.router)
    app.include_router(analysis.router)
    app.include_router(chat.router)
    app.include_router(reports.router)

    # --- Static files & frontend ---------------------------------------- #
    app.mount("/static", StaticFiles(directory=str(settings.frontend_dir)), name="static")

    @app.get("/", include_in_schema=False)
    def root() -> FileResponse:
        return FileResponse(str(settings.index_file))

    @app.get("/index.html", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(str(settings.index_file))

    # --- Exception handlers ---------------------------------------------- #
    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):  # noqa: ANN001
        detail = exc.detail
        if hasattr(detail, "model_dump"):
            detail = detail.model_dump()
        elif hasattr(detail, "dict"):
            detail = detail.dict()
        if isinstance(detail, dict):
            error = detail
        else:
            error = {"code": "HTTP_ERROR", "message": str(detail)}
        logger.warning(
            "HTTP %s on %s: %s", exc.status_code, request.url.path, error.get("code")
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"success": False, "error": error},
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):  # noqa: ANN001
        logger.warning("Request validation error on %s: %s", request.url.path, exc.errors()[:3])
        return JSONResponse(
            status_code=422,
            content={
                "success": False,
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "The request payload is invalid.",
                    "details": exc.errors()[:5],
                },
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception):  # noqa: ANN001
        logger.exception("Unhandled error on %s: %s", request.url.path, exc.__class__.__name__)
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected server error occurred. Please try again.",
                },
            },
        )

    return app


app = create_app()
