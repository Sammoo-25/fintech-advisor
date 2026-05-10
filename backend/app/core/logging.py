"""
Structured logging configuration using structlog.

Decision: structlog over plain logging because:
1. Every log line is JSON-serializable out of the box
2. Context (request_id, user_id) can be bound once and flows into all subsequent logs
3. Output format can switch between JSON (production) and pretty-colored console (dev)
   with a single env var — no code changes

Usage:
    from app.core.logging import get_logger
    logger = get_logger(__name__)
    logger.info("user_registered", user_id=str(user.id), email=user.email)
"""

import logging
import sys
from typing import Any

import structlog
from structlog.types import EventDict, WrappedLogger

from app.core.config import settings


def add_app_context(
    logger: WrappedLogger,
    method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """Inject static app-level context into every log line."""
    event_dict["app"] = settings.APP_NAME
    event_dict["version"] = settings.APP_VERSION
    event_dict["environment"] = settings.ENVIRONMENT
    return event_dict


def drop_color_message_key(
    logger: WrappedLogger,
    method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """
    Uvicorn adds a 'color_message' key for its colored console output.
    Remove it so it doesn't leak into JSON logs.
    """
    event_dict.pop("color_message", None)
    return event_dict


def setup_logging() -> None:
    """
    Configure structlog for the entire application.
    Call this once at startup, before any log statements.
    """
    log_level = getattr(logging, settings.LOG_LEVEL, logging.INFO)

    # Shared processors — run for every log event regardless of format
    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        add_app_context,
        drop_color_message_key,
    ]

    if settings.LOG_FORMAT == "json":
        # Production: pure JSON, one object per line
        # Compatible with Datadog, CloudWatch, Loki, etc.
        renderer = structlog.processors.JSONRenderer()
    else:
        # Development: colored, human-readable
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=shared_processors
        + [
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.ExceptionRenderer(),
            renderer,
        ],
        foreign_pre_chain=shared_processors,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    # Root logger
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(log_level)

    # Suppress noisy third-party loggers
    for noisy in ["uvicorn.access", "sqlalchemy.engine", "httpx", "httpcore"]:
        logging.getLogger(noisy).setLevel(logging.WARNING)

    # Keep uvicorn error logs
    logging.getLogger("uvicorn.error").setLevel(log_level)


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """
    Get a named structlog logger.

    Example:
        logger = get_logger(__name__)
        logger.info("payment_processed", amount=100.0, currency="USD")
    """
    return structlog.get_logger(name)
