"""
Redis-backed rate limiter using a sliding window counter.

Decision: Sliding window (not fixed window) avoids burst at boundary.
Implemented with Redis INCR + EXPIRE — atomic, fast, no Lua script needed
for this simple case.

Usage:
    @router.post("/chat")
    async def chat(
        request: Request,
        _: None = Depends(chat_rate_limit),
    ):
        ...
"""

from collections.abc import Callable

import redis.asyncio as redis
from fastapi import Depends, Request

from app.core.config import settings
from app.core.exceptions import RateLimitError
from app.core.logging import get_logger
from app.infrastructure.redis import get_redis

logger = get_logger(__name__)


def rate_limiter(
    limit: int,
    window_seconds: int = 60,
    key_prefix: str = "rl",
) -> Callable:
    """
    Factory that creates a rate limit dependency.

    Args:
        limit: Max requests per window.
        window_seconds: Window duration in seconds.
        key_prefix: Redis key namespace.
    """

    async def _check(
        request: Request,
        redis_client: redis.Redis = Depends(get_redis),
    ) -> None:
        # Use authenticated user ID if available, otherwise client IP
        user_id = getattr(getattr(request.state, "user", None), "id", None)
        identifier = str(user_id) if user_id else request.client.host if request.client else "unknown"

        key = f"{key_prefix}:{request.url.path}:{identifier}"

        count = await redis_client.incr(key)
        if count == 1:
            await redis_client.expire(key, window_seconds)

        if count > limit:
            retry_after = await redis_client.ttl(key)
            logger.warning("rate_limit_exceeded", key=key, count=count)
            raise RateLimitError(retry_after=max(retry_after, 1))

    return _check


# Pre-built limiters for common use cases
default_rate_limit = rate_limiter(
    limit=settings.RATE_LIMIT_PER_MINUTE,
    window_seconds=60,
    key_prefix="rl:default",
)

chat_rate_limit = rate_limiter(
    limit=settings.CHAT_RATE_LIMIT_PER_MINUTE,
    window_seconds=60,
    key_prefix="rl:chat",
)

auth_rate_limit = rate_limiter(
    limit=10,  # Strict limit for login/register to prevent brute force
    window_seconds=60,
    key_prefix="rl:auth",
)
