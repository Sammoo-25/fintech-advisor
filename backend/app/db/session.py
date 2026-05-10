"""
Async database session management.

Decision: We use asyncpg as the async driver (fastest Postgres driver for Python)
with SQLAlchemy 2.0's async session interface. The engine is a module-level singleton
created once at startup and shared across all requests — connection pooling happens
at the engine level, not per-request.

The get_db() dependency yields a session per-request and guarantees rollback on error.
"""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# ── Engine ─────────────────────────────────────────────────────────────────────
# Pool configuration:
# - pool_size: persistent connections kept alive. Set to match expected concurrency.
# - max_overflow: temporary extra connections allowed under peak load.
# - pool_timeout: max wait for a connection from the pool before raising.
# - pool_pre_ping: checks connection health before use, handles stale connections.
# - pool_recycle: recycle connections older than 1h to avoid TCP timeouts from load balancers.

engine: AsyncEngine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DB_ECHO,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_timeout=settings.DB_POOL_TIMEOUT,
    pool_pre_ping=True,
    pool_recycle=3600,
    # json_serializer and json_deserializer can be customized for orjson here
)

# Session factory — call AsyncSessionLocal() to get an AsyncSession
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    # expire_on_commit=False: after commit, accessing attributes doesn't trigger
    # a reload query. Important in async context where the session may be closed.
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI dependency that provides a database session per request.

    Automatically rolls back on exception. Always closes the session
    on request completion, returning the connection to the pool.

    Usage in endpoint:
        @router.get("/users/{id}")
        async def get_user(db: AsyncSession = Depends(get_db)):
            ...
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def check_database_connection() -> bool:
    """
    Health check: verify the database is reachable.
    Used by the /health/ready endpoint.
    """
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(__import__("sqlalchemy").text("SELECT 1"))
        return True
    except Exception as e:
        logger.error("database_health_check_failed", error=str(e))
        return False
