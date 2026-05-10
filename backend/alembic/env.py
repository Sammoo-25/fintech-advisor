"""
Alembic migration environment.

This file configures how Alembic connects to the database and discovers
models for autogenerate (alembic revision --autogenerate).

Decision: We use the sync psycopg2 driver for Alembic because Alembic's
run_migrations_online is synchronous. The async driver (asyncpg) can't be
used directly. We maintain a separate DATABASE_URL_SYNC for this purpose.

Critical: ALL model modules must be imported here for autogenerate to detect them.
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

# Import the Base that all models inherit from
from app.db.base import Base

# Import ALL model modules — autogenerate scans Base.metadata.tables
# If a model isn't imported here, its table won't be detected
from app.domains.conversations.models import Conversation, Message, UserTokenUsage  # noqa: F401
from app.domains.financial.models import (  # noqa: F401
    Account,
    FinancialProfile,
    Goal,
)
from app.domains.users.models import User, UserSession  # noqa: F401

# Alembic config object — provides .ini file values
config = context.config

# Set up Python logging from alembic.ini's [loggers] section
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# This is the MetaData object used by autogenerate
target_metadata = Base.metadata


def get_url() -> str:
    """
    Get the database URL from our settings.
    Import here to avoid circular imports at module load time.
    """
    from app.core.config import settings
    return settings.DATABASE_URL


def run_migrations_offline() -> None:
    """
    Run migrations in 'offline' mode — generate SQL script without a live DB.
    Useful for review before applying to production.
    """
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,          # Detect column type changes
        compare_server_default=True, # Detect default value changes
        include_schemas=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """
    Run migrations asynchronously.
    Creates an async engine, acquires a sync connection from it, and runs migrations.
    """
    # Use the async URL but run sync migrations through the connection
    url = get_url()
    connectable = create_async_engine(url, poolclass=pool.NullPool)

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode — connect to a live database."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
