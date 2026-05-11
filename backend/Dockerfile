# ── Stage 1: Builder ──────────────────────────────────────────────────────────
# Install dependencies in a separate stage to keep the final image lean.
# Only the installed packages (not pip cache, not build tools) are copied over.
FROM python:3.11-slim AS builder

WORKDIR /app

# Install build dependencies needed for some Python packages (e.g., psycopg2, bcrypt)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Install hatch (build backend) and dependencies
# Copy only dependency files first to leverage Docker layer cache —
# if pyproject.toml hasn't changed, this layer is cached
COPY pyproject.toml .

# Install all dependencies into /app/.venv
RUN pip install --no-cache-dir hatch && \
    pip install --no-cache-dir \
    fastapi==0.111.0 \
    uvicorn[standard]==0.29.0 \
    python-multipart==0.0.9 \
    "sqlalchemy[asyncio]==2.0.30" \
    asyncpg==0.29.0 \
    alembic==1.13.1 \
    pgvector==0.2.5 \
    "redis[hiredis]==5.0.4" \
    "python-jose[cryptography]==3.3.0" \
    "passlib[bcrypt]==1.7.4" \
    bcrypt==4.0.1 \
    cryptography==42.0.7 \
    pydantic==2.7.1 \
    pydantic-settings==2.2.1 \
    python-dotenv==1.0.1 \
    structlog==24.1.0 \
    python-json-logger==2.0.7 \
    httpx==0.27.0 \
    "celery[redis]==5.4.0" \
    python-dateutil==2.9.0 \
    orjson==3.10.3 \
    tenacity==8.3.0 \
    psycopg2-binary==2.9.9 \
    sse-starlette==2.1.0 \
    anthropic==0.28.0 \
    tiktoken==0.7.0


# ── Stage 2: Production image ─────────────────────────────────────────────────
FROM python:3.11-slim AS production

# Security: run as non-root user
# Decision: UID 1000 is the conventional first non-root user in Linux containers
RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid appuser --shell /bin/bash --create-home appuser

WORKDIR /app

# Runtime dependencies only (no compilers)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy installed packages from builder
COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy application code
COPY --chown=appuser:appuser . .

# Switch to non-root user
USER appuser

# Metadata
LABEL maintainer="fintech-advisor" \
      version="0.1.0" \
      description="Fintech AI Advisor Backend"

EXPOSE 8000

# Health check — uses the liveness endpoint
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD curl -f http://localhost:8000/api/v1/health/live || exit 1

# Default command — override in docker-compose for dev (with --reload)
CMD ["uvicorn", "app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--workers", "1", \
     "--proxy-headers", \
     "--forwarded-allow-ips", "*"]
