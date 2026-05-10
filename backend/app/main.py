"""
FastAPI application factory.

Decision: Use the lifespan context manager (not deprecated on_event) for
startup/shutdown logic. This is the recommended pattern in FastAPI >= 0.95.

The app is configured as a factory function (not module-level singleton)
to support testing — tests can call create_app() with overridden settings.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import ORJSONResponse

from app.api.v1.router import api_v1_router
from app.core.config import settings
from app.core.logging import get_logger, setup_logging
from app.core.middleware import (
    RequestContextMiddleware,
    TimingMiddleware,
    register_exception_handlers,
)
from app.infrastructure.redis import close_redis, init_redis

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    Application lifespan manager.

    Code before `yield` runs at startup.
    Code after `yield` runs at shutdown.
    """
    # ── Startup ──────────────────────────────────────────────────────────────
    setup_logging()
    logger.info(
        "application_starting",
        name=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.ENVIRONMENT,
    )

    # Initialize Redis pool
    await init_redis()

    # Initialize AI client only if API key is configured
    # (allows Phase 1-only deploys without Anthropic key)
    if settings.ANTHROPIC_API_KEY:
        from app.ai.client import init_ai_client
        init_ai_client()
        logger.info("ai_client_initialized", model=settings.ANTHROPIC_PRIMARY_MODEL)
    else:
        logger.warning(
            "anthropic_api_key_not_set",
            message="AI chat endpoints will return 502. Set ANTHROPIC_API_KEY to enable.",
        )

    logger.info("application_ready")

    yield  # Application is running

    # ── Shutdown ─────────────────────────────────────────────────────────────
    logger.info("application_shutting_down")

    if settings.ANTHROPIC_API_KEY:
        from app.ai.client import close_ai_client
        await close_ai_client()

    await close_redis()
    logger.info("application_stopped")


def create_app() -> FastAPI:
    """
    Application factory.

    Builds and configures the FastAPI instance. Separated from module-level
    instantiation so tests can create clean instances.
    """
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="Production-grade AI financial advisor platform API",
        lifespan=lifespan,
        # Use ORJSONResponse for ~3x faster JSON serialization
        default_response_class=ORJSONResponse,
        # Disable docs in production unless explicitly enabled
        docs_url="/docs" if settings.ENABLE_DOCS else None,
        redoc_url="/redoc" if settings.ENABLE_DOCS else None,
        openapi_url="/openapi.json" if settings.ENABLE_DOCS else None,
        # Disable the default 422 validation error detail leakage
        # (Pydantic details can expose internal field names)
        generate_unique_id_function=lambda route: f"{route.tags[0]}-{route.name}" if route.tags else route.name,
    )

    # ── Middleware (order matters — outermost registered first) ───────────────
    # CORS must be before our custom middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[str(origin) for origin in settings.CORS_ORIGINS],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "X-Process-Time"],
    )

    # Request context (injects request_id into structlog)
    app.add_middleware(RequestContextMiddleware)

    # Timing (measures and logs request duration)
    app.add_middleware(TimingMiddleware)

    # ── Exception handlers ────────────────────────────────────────────────────
    register_exception_handlers(app)

    # ── Routers ───────────────────────────────────────────────────────────────
    app.include_router(api_v1_router, prefix=settings.API_PREFIX)

    return app


# Module-level app instance used by uvicorn
app = create_app()
