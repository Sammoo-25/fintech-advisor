"""
Anthropic API client wrapper.

This is the ONLY file in the codebase that imports from `anthropic`.
Everything above this layer uses our domain types and exceptions.

Responsibilities:
1. Initialize and hold the Anthropic async client (singleton via DI)
2. Normalize all Anthropic exceptions into our domain exceptions
3. Apply retry logic with exponential backoff
4. Log every API call with latency, token counts, model, status
5. Support both streaming and non-streaming completions
6. Enforce per-request timeout

Decision: We use tenacity for retry rather than the SDK's built-in retry
because we want fine-grained control over which errors are retried and
need to log each attempt for observability.

The client is injected via FastAPI's Depends() system (see get_ai_client below),
making it mockable in tests without monkeypatching module-level state.
"""

import time
from collections.abc import AsyncGenerator

import anthropic
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.ai.exceptions import (
    AIContextLengthError,
    AIInvalidRequestError,
    AIRateLimitError,
    AIServiceError,
    AITimeoutError,
)
from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class AnthropicClient:
    """
    Async wrapper around the Anthropic Python SDK.

    Instantiated once at application startup and shared via dependency injection.
    Thread-safe: the underlying httpx client uses connection pooling.
    """

    def __init__(self) -> None:
        if not settings.ANTHROPIC_API_KEY:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. "
                "Add it to your .env file before starting the AI service."
            )

        self._client = anthropic.AsyncAnthropic(
            api_key=settings.ANTHROPIC_API_KEY,
            # httpx timeout: connect=5s, read=120s (long for streaming)
            timeout=anthropic.Timeout(
                connect=5.0,
                read=120.0,
                write=10.0,
                pool=5.0,
            ),
            max_retries=0,  # We handle retries ourselves via tenacity
        )

        logger.info(
            "anthropic_client_initialized",
            primary_model=settings.ANTHROPIC_PRIMARY_MODEL,
            fast_model=settings.ANTHROPIC_FAST_MODEL,
        )

    async def complete(
        self,
        messages: list[dict[str, str]],
        system: str,
        model: str | None = None,
        max_tokens: int | None = None,
        temperature: float = 0.7,
        metadata: dict | None = None,
    ) -> tuple[str, int, int]:
        """
        Non-streaming completion. Returns (content, input_tokens, output_tokens).

        Raises:
            AIRateLimitError, AIContextLengthError, AIServiceError, AITimeoutError
        """
        model = model or settings.ANTHROPIC_PRIMARY_MODEL
        max_tokens = max_tokens or settings.ANTHROPIC_MAX_TOKENS

        call_meta = {
            "model": model,
            "message_count": len(messages),
            **(metadata or {}),
        }

        attempt = 0
        start = time.perf_counter()

        try:
            async for attempt_ctx in AsyncRetrying(
                retry=retry_if_exception_type(AIRateLimitError),
                stop=stop_after_attempt(3),
                wait=wait_exponential(multiplier=1, min=4, max=30),
                reraise=True,
            ):
                with attempt_ctx:
                    attempt += 1
                    if attempt > 1:
                        logger.warning("anthropic_retry", attempt=attempt, **call_meta)

                    response = await self._client.messages.create(
                        model=model,
                        max_tokens=max_tokens,
                        system=system,
                        messages=messages,  # type: ignore[arg-type]
                        temperature=temperature,
                    )

        except anthropic.RateLimitError as e:
            raise AIRateLimitError(retry_after=60) from e
        except anthropic.APITimeoutError as e:
            raise AITimeoutError() from e
        except anthropic.BadRequestError as e:
            msg = str(e).lower()
            if "context" in msg or "too long" in msg or "token" in msg:
                raise AIContextLengthError(token_count=0, limit=200_000) from e
            raise AIInvalidRequestError(str(e)) from e
        except anthropic.AuthenticationError as e:
            logger.critical("anthropic_auth_error", error=str(e))
            raise AIServiceError("Authentication failed — check ANTHROPIC_API_KEY") from e
        except anthropic.APIStatusError as e:
            raise AIServiceError(f"API error {e.status_code}", status_code=e.status_code) from e
        except anthropic.APIConnectionError as e:
            raise AIServiceError("Connection to Anthropic API failed") from e

        latency_ms = round((time.perf_counter() - start) * 1000, 1)
        input_tokens = response.usage.input_tokens
        output_tokens = response.usage.output_tokens
        content = response.content[0].text if response.content else ""

        logger.info(
            "anthropic_completion",
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            stop_reason=response.stop_reason,
            **call_meta,
        )

        return content, input_tokens, output_tokens

    async def stream(
        self,
        messages: list[dict[str, str]],
        system: str,
        model: str | None = None,
        max_tokens: int | None = None,
        temperature: float = 0.7,
        metadata: dict | None = None,
    ) -> AsyncGenerator[tuple[str, int | None, int | None], None]:
        """
        Streaming completion. Yields (chunk_text, input_tokens, output_tokens).

        input_tokens and output_tokens are None for intermediate chunks.
        The final chunk carries the actual token counts from usage data.
        """
        model = model or settings.ANTHROPIC_PRIMARY_MODEL
        max_tokens = max_tokens or settings.ANTHROPIC_MAX_TOKENS

        call_meta = {
            "model": model,
            "streaming": True,
            "message_count": len(messages),
            **(metadata or {}),
        }

        start = time.perf_counter()
        accumulated_text = ""
        input_tokens: int | None = None
        output_tokens: int | None = None

        try:
            async with self._client.messages.stream(
                model=model,
                max_tokens=max_tokens,
                system=system,
                messages=messages,  # type: ignore[arg-type]
                temperature=temperature,
            ) as stream:
                async for text in stream.text_stream:
                    accumulated_text += text
                    yield text, None, None

                # After stream completes, get the final message with usage
                final_message = await stream.get_final_message()
                input_tokens = final_message.usage.input_tokens
                output_tokens = final_message.usage.output_tokens

        except anthropic.RateLimitError as e:
            raise AIRateLimitError(retry_after=60) from e
        except anthropic.APITimeoutError as e:
            raise AITimeoutError() from e
        except anthropic.BadRequestError as e:
            raise AIInvalidRequestError(str(e)) from e
        except anthropic.AuthenticationError as e:
            logger.critical("anthropic_auth_error_stream", error=str(e))
            raise AIServiceError("Authentication failed — check ANTHROPIC_API_KEY") from e
        except anthropic.APIStatusError as e:
            raise AIServiceError(f"API error {e.status_code}", status_code=e.status_code) from e
        except anthropic.APIConnectionError as e:
            raise AIServiceError("Connection to Anthropic API failed") from e

        latency_ms = round((time.perf_counter() - start) * 1000, 1)

        logger.info(
            "anthropic_stream_complete",
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            response_chars=len(accumulated_text),
            **call_meta,
        )

        # Final sentinel yield with token counts
        yield "", input_tokens, output_tokens

    async def close(self) -> None:
        """Close the underlying httpx connections. Called on app shutdown."""
        await self._client.close()


# ── Singleton management ───────────────────────────────────────────────────────

_client_instance: AnthropicClient | None = None


def init_ai_client() -> AnthropicClient:
    """
    Create and store the singleton AnthropicClient.
    Called once in the FastAPI lifespan startup handler.
    """
    global _client_instance
    _client_instance = AnthropicClient()
    return _client_instance


async def close_ai_client() -> None:
    """Close the client. Called in lifespan shutdown."""
    global _client_instance
    if _client_instance:
        await _client_instance.close()
        _client_instance = None


def get_ai_client() -> AnthropicClient:
    """
    FastAPI dependency — returns the singleton client.
    Raises AIServiceError (→ 502) if the key is not configured,
    so the caller gets a proper JSON error response instead of a 500.
    """
    if _client_instance is None:
        raise AIServiceError(
            "AI chat is not available — ANTHROPIC_API_KEY is not configured on this server.",
        )
    return _client_instance
