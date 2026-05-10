"""
ASGI middleware stack.

Middleware executes in reverse registration order (outermost wraps innermost).
Registration order in main.py determines execution order.

Middlewares in this file:
1. RequestContextMiddleware — injects a unique request_id into every request
   and binds it to the structlog context, so every log line for a request
   shares the same ID. Essential for distributed tracing.

2. TimingMiddleware — records request duration and adds it to the response
   header and log line. Useful for performance monitoring.

3. Exception handlers (registered as FastAPI exception handlers, not middleware)
   map domain exceptions to appropriate HTTP status codes.
"""

import time
import uuid
from collections.abc import Callable

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import ORJSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.exceptions import (
    AppError,
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    DatabaseError,
    ExternalServiceError,
    NotFoundError,
    RateLimitError,
    TokenBudgetExceededError,
    ValidationError,
)
from app.core.logging import get_logger

logger = get_logger(__name__)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """
    Attach a unique request_id to each request.

    The ID is:
    - Added to the structlog context (flows into all log lines for this request)
    - Added to the response header (X-Request-ID)
    - Useful for correlating logs with client-side error reports
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = str(uuid.uuid4())

        # Bind to structlog context — all logs within this request will carry this
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
        )

        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


class TimingMiddleware(BaseHTTPMiddleware):
    """
    Measure and log request duration.
    Adds X-Process-Time header for client-side performance monitoring.
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)

        response.headers["X-Process-Time"] = f"{duration_ms}ms"

        # Only log non-health-check requests to reduce noise
        if not request.url.path.startswith("/api/v1/health"):
            logger.info(
                "request_completed",
                status_code=response.status_code,
                duration_ms=duration_ms,
            )

        return response


# ── Exception → HTTP mapping ───────────────────────────────────────────────────

def _error_response(
    status_code: int,
    error: AppError,
    request_id: str | None = None,
) -> ORJSONResponse:
    body = {
        "error": {
            "code": error.code,
            "message": error.message,
            "details": error.details,
        },
        "request_id": request_id,
    }
    return ORJSONResponse(status_code=status_code, content=body)


def register_exception_handlers(app: FastAPI) -> None:
    """
    Register all domain exception → HTTP status code mappings.
    Called once during app factory setup.
    """
    from app.ai.exceptions import (
        AIContextLengthError,
        AIRateLimitError,
        AIServiceError,
        AITimeoutError,
        AITokenBudgetError,
    )

    @app.exception_handler(AITokenBudgetError)
    async def handle_ai_budget(request: Request, exc: AITokenBudgetError) -> ORJSONResponse:
        logger.warning("ai_token_budget_exceeded", message=exc.message)
        return _error_response(429, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(AIRateLimitError)
    async def handle_ai_rate_limit(request: Request, exc: AIRateLimitError) -> ORJSONResponse:
        logger.warning("ai_rate_limit", retry_after=exc.retry_after)
        response = _error_response(429, exc, getattr(request.state, "request_id", None))
        response.headers["Retry-After"] = str(exc.retry_after)
        return response

    @app.exception_handler(AIContextLengthError)
    async def handle_ai_context(request: Request, exc: AIContextLengthError) -> ORJSONResponse:
        return _error_response(422, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(AITimeoutError)
    async def handle_ai_timeout(request: Request, exc: AITimeoutError) -> ORJSONResponse:
        logger.error("ai_timeout")
        return _error_response(504, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(AIServiceError)
    async def handle_ai_service(request: Request, exc: AIServiceError) -> ORJSONResponse:
        logger.error("ai_service_error", message=exc.message)
        return _error_response(502, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(AuthenticationError)
    async def handle_auth(request: Request, exc: AuthenticationError) -> ORJSONResponse:
        logger.warning("authentication_error", message=exc.message)
        return _error_response(401, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(AuthorizationError)
    async def handle_authz(request: Request, exc: AuthorizationError) -> ORJSONResponse:
        logger.warning("authorization_error", message=exc.message)
        return _error_response(403, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(NotFoundError)
    async def handle_not_found(request: Request, exc: NotFoundError) -> ORJSONResponse:
        return _error_response(404, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(ConflictError)
    async def handle_conflict(request: Request, exc: ConflictError) -> ORJSONResponse:
        return _error_response(409, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(ValidationError)
    async def handle_validation(request: Request, exc: ValidationError) -> ORJSONResponse:
        return _error_response(422, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(RateLimitError)
    async def handle_rate_limit(request: Request, exc: RateLimitError) -> ORJSONResponse:
        response = _error_response(429, exc, getattr(request.state, "request_id", None))
        response.headers["Retry-After"] = str(exc.retry_after)
        return response

    @app.exception_handler(TokenBudgetExceededError)
    async def handle_budget(request: Request, exc: TokenBudgetExceededError) -> ORJSONResponse:
        return _error_response(429, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(DatabaseError)
    async def handle_db(request: Request, exc: DatabaseError) -> ORJSONResponse:
        logger.error("database_error", message=exc.message)
        return _error_response(500, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(ExternalServiceError)
    async def handle_external(request: Request, exc: ExternalServiceError) -> ORJSONResponse:
        logger.error("external_service_error", message=exc.message, details=exc.details)
        return _error_response(502, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(AppError)
    async def handle_generic(request: Request, exc: AppError) -> ORJSONResponse:
        logger.error("unhandled_app_error", code=exc.code, message=exc.message)
        return _error_response(500, exc, getattr(request.state, "request_id", None))

    @app.exception_handler(Exception)
    async def handle_unhandled(request: Request, exc: Exception) -> ORJSONResponse:
        logger.exception("unhandled_exception", exc_info=exc)
        return ORJSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_server_error",
                    "message": "An unexpected error occurred",
                    "details": {},
                },
                "request_id": getattr(request.state, "request_id", None),
            },
        )
