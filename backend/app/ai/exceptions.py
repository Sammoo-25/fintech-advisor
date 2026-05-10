"""
AI-specific exception types.

These extend the base AppError hierarchy from core/exceptions.py.
Keeping them in the ai/ package means the rest of the application
never imports from anthropic directly — only from this module.

The exception hierarchy mirrors how we want to handle errors at the API layer:
- AIRateLimitError → 429 (same handler as RateLimitError)
- AIContextLengthError → 422 (bad request — conversation too long)
- AIServiceError → 502 (upstream dependency failed)
- AITokenBudgetError → 429 (user exhausted monthly budget)
"""

from app.core.exceptions import AppError, ExternalServiceError


class AIServiceError(ExternalServiceError):
    """Raised when the Anthropic API returns an unexpected error."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(service="Anthropic", message=message)
        self.status_code = status_code
        self.code = "ai_service_error"


class AIRateLimitError(AppError):
    """
    Raised when Anthropic's API-level rate limit is hit.
    Different from our per-user rate limit — this is the provider's limit.
    Triggers exponential backoff in the client.
    """

    def __init__(self, retry_after: int = 60) -> None:
        super().__init__(
            message="AI service is temporarily overloaded. Please try again shortly.",
            code="ai_rate_limit",
            details={"retry_after_seconds": retry_after},
        )
        self.retry_after = retry_after


class AIContextLengthError(AppError):
    """
    Raised when the conversation history exceeds the model's context window
    even after our truncation strategy has been applied.
    This should be rare — indicates a very long single message.
    """

    def __init__(self, token_count: int, limit: int) -> None:
        super().__init__(
            message=(
                f"Message is too long for the AI to process "
                f"({token_count:,} tokens, limit {limit:,}). "
                "Please start a new conversation."
            ),
            code="ai_context_length_exceeded",
            details={"token_count": token_count, "limit": limit},
        )


class AITokenBudgetError(AppError):
    """
    Raised when a user has consumed their monthly AI token budget.
    Enforced at our layer before calling Anthropic to avoid surprise bills.
    """

    def __init__(self, used: int, limit: int) -> None:
        super().__init__(
            message="Monthly AI usage limit reached. Budget resets on the 1st of next month.",
            code="ai_token_budget_exceeded",
            details={"tokens_used": used, "monthly_limit": limit},
        )


class AIInvalidRequestError(AppError):
    """Raised when the request to Anthropic is structurally invalid."""

    def __init__(self, message: str) -> None:
        super().__init__(
            message=f"Invalid AI request: {message}",
            code="ai_invalid_request",
        )


class AITimeoutError(AppError):
    """Raised when the Anthropic API call exceeds the configured timeout."""

    def __init__(self) -> None:
        super().__init__(
            message="AI response timed out. Please try again.",
            code="ai_timeout",
        )
