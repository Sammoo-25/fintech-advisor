"""
Health check endpoints.

Two endpoints following Kubernetes probe conventions:
- /health/live  → liveness probe: is the process running? Always returns 200 if up.
- /health/ready → readiness probe: can the service handle traffic?
                  Checks DB and Redis connectivity.

Docker HEALTHCHECK and K8s liveness/readiness probes both use these.
The readiness check is also useful for load balancers (e.g., ALB health checks).
"""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from fastapi.responses import ORJSONResponse

from app.core.config import settings
from app.db.session import check_database_connection
from app.infrastructure.redis import check_redis_connection

router = APIRouter(prefix="/health", tags=["Health"])


@router.get(
    "/live",
    summary="Liveness probe",
    include_in_schema=False,  # Don't clutter OpenAPI docs
)
async def liveness() -> ORJSONResponse:
    """
    Simple liveness check.
    If this endpoint responds, the process is alive and the event loop is healthy.
    """
    return ORJSONResponse(
        status_code=200,
        content={
            "status": "alive",
            "timestamp": datetime.now(UTC).isoformat(),
            "version": settings.APP_VERSION,
        },
    )


@router.get(
    "/ready",
    summary="Readiness probe",
    include_in_schema=False,
)
async def readiness() -> ORJSONResponse:
    """
    Readiness check.
    Verifies DB and Redis are reachable before accepting traffic.
    Returns 503 if any dependency is down.
    """
    db_ok = await check_database_connection()
    redis_ok = await check_redis_connection()

    all_ok = db_ok and redis_ok
    status_code = 200 if all_ok else 503

    return ORJSONResponse(
        status_code=status_code,
        content={
            "status": "ready" if all_ok else "not_ready",
            "timestamp": datetime.now(UTC).isoformat(),
            "version": settings.APP_VERSION,
            "checks": {
                "database": "ok" if db_ok else "error",
                "redis": "ok" if redis_ok else "error",
            },
        },
    )
