"""
Domain exception hierarchy.

Decision: Define typed exceptions at the domain level rather than raising
HTTPException directly from services. This keeps business logic decoupled
from HTTP semantics — the same service can be called from an HTTP endpoint,
a Celery task, or a Telegram webhook without change.

The API middleware layer (middleware.py) maps these to appropriate HTTP responses.
"""

from typing import Any


class AppError(Exception):
    """
    Base class for all application exceptions.
    Carries a machine-readable code and human-readable message.
    """

    def __init__(
        self,
        message: str,
        code: str = "internal_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        self.message = message
        self.code = code
        self.details = details or {}
        super().__init__(message)


# ── Auth Errors ────────────────────────────────────────────────────────────────

class AuthenticationError(AppError):
    """Raised when credentials are invalid or missing."""
    def __init__(self, message: str = "Authentication required") -> None:
        super().__init__(message=message, code="authentication_error")


class AuthorizationError(AppError):
    """Raised when a user lacks permission for an action."""
    def __init__(self, message: str = "Insufficient permissions") -> None:
        super().__init__(message=message, code="authorization_error")


class TokenExpiredError(AuthenticationError):
    """Raised when a JWT has expired."""
    def __init__(self) -> None:
        super().__init__(message="Token has expired")
        self.code = "token_expired"


class InvalidTokenError(AuthenticationError):
    """Raised when a JWT is malformed or has an invalid signature."""
    def __init__(self) -> None:
        super().__init__(message="Invalid token")
        self.code = "invalid_token"


# ── Resource Errors ────────────────────────────────────────────────────────────

class NotFoundError(AppError):
    """Raised when a requested resource doesn't exist."""
    def __init__(self, resource: str, identifier: Any = None) -> None:
        detail = f"{resource} not found"
        if identifier is not None:
            detail = f"{resource} '{identifier}' not found"
        super().__init__(message=detail, code="not_found", details={"resource": resource})


class ConflictError(AppError):
    """Raised when an operation would violate a uniqueness constraint."""
    def __init__(self, message: str, field: str | None = None) -> None:
        details = {"field": field} if field else {}
        super().__init__(message=message, code="conflict", details=details)


class ValidationError(AppError):
    """Raised when business-level validation fails (beyond Pydantic)."""
    def __init__(self, message: str, field: str | None = None) -> None:
        details = {"field": field} if field else {}
        super().__init__(message=message, code="validation_error", details=details)


# ── Rate Limit & Quota Errors ──────────────────────────────────────────────────

class RateLimitError(AppError):
    """Raised when a user exceeds the allowed request rate."""
    def __init__(self, retry_after: int = 60) -> None:
        super().__init__(
            message="Rate limit exceeded. Please slow down.",
            code="rate_limit_exceeded",
            details={"retry_after_seconds": retry_after},
        )
        self.retry_after = retry_after


class TokenBudgetExceededError(AppError):
    """Raised when a user has exceeded their monthly AI token budget."""
    def __init__(self) -> None:
        super().__init__(
            message="Monthly AI usage limit reached",
            code="token_budget_exceeded",
        )


# ── Infrastructure Errors ──────────────────────────────────────────────────────

class DatabaseError(AppError):
    """Raised when a database operation fails unexpectedly."""
    def __init__(self, message: str = "Database operation failed") -> None:
        super().__init__(message=message, code="database_error")


class ExternalServiceError(AppError):
    """Raised when a call to an external service (Anthropic, Telegram) fails."""
    def __init__(self, service: str, message: str) -> None:
        super().__init__(
            message=f"{service}: {message}",
            code="external_service_error",
            details={"service": service},
        )
