"""
Redis client management.

Decision: Use a module-level connection pool rather than creating a new
connection per request. The pool is initialized at startup and shared
across all coroutines — same pattern as the DB engine.

redis.asyncio (formerly aioredis) is bundled with the redis-py client
since 4.2.0, so no separate package is needed.
"""

from collections.abc import AsyncGenerator

import redis.asyncio as redis

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# Module-level pool — initialized by startup event, torn down by shutdown event
_redis_pool: redis.ConnectionPool | None = None


def create_redis_pool() -> redis.ConnectionPool:
    """Create the Redis connection pool. Call once at startup."""
    return redis.ConnectionPool.from_url(
        settings.REDIS_URL,
        max_connections=20,
        decode_responses=True,  # Return str instead of bytes
        socket_timeout=5,
        socket_connect_timeout=5,
        retry_on_timeout=True,
    )


async def init_redis() -> None:
    """Initialize the Redis pool. Called in FastAPI lifespan startup."""
    global _redis_pool
    _redis_pool = create_redis_pool()
    # Verify connection
    client = redis.Redis(connection_pool=_redis_pool)
    try:
        await client.ping()
        logger.info("redis_connected", url=settings.REDIS_URL.split("@")[-1])
    except Exception as e:
        logger.error("redis_connection_failed", error=str(e))
        raise
    finally:
        await client.aclose()


async def close_redis() -> None:
    """Close the Redis pool. Called in FastAPI lifespan shutdown."""
    global _redis_pool
    if _redis_pool:
        await _redis_pool.aclose()
        logger.info("redis_pool_closed")


def get_redis_client() -> redis.Redis:
    """
    Get a Redis client from the pool (synchronous — no IO).
    The pool must be initialized before calling this.
    """
    if not _redis_pool:
        raise RuntimeError("Redis pool not initialized. Call init_redis() first.")
    return redis.Redis(connection_pool=_redis_pool)


async def get_redis() -> AsyncGenerator[redis.Redis, None]:
    """
    FastAPI dependency that yields a Redis client.

    Usage:
        @router.post("/foo")
        async def foo(redis: redis.Redis = Depends(get_redis)):
            ...
    """
    client = get_redis_client()
    try:
        yield client
    finally:
        await client.aclose()


async def check_redis_connection() -> bool:
    """Health check: verify Redis is reachable."""
    try:
        client = get_redis_client()
        await client.ping()
        await client.aclose()
        return True
    except Exception as e:
        logger.error("redis_health_check_failed", error=str(e))
        return False
