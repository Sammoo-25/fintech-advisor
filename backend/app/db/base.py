"""
SQLAlchemy declarative base and reusable model mixins.

Decision: All models inherit from Base (for the ORM) and TimestampMixin
(for audit fields). UUIDs as primary keys are mandatory — integer PKs leak
user counts and complicate horizontal sharding.

The SoftDeleteMixin is available for models that need logical deletion
(financial records should never be hard-deleted for audit trail purposes).
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """
    Base class for all SQLAlchemy models.
    Provides the metadata registry used by Alembic.
    """
    pass


class TimestampMixin:
    """
    Adds created_at and updated_at to any model.

    server_default=func.now() sets the value at the DB level — this ensures
    correctness even if records are inserted outside of the application.
    onupdate=func.now() automatically updates the column on any UPDATE.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,  # Querying by date range is common
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class UUIDPrimaryKeyMixin:
    """
    UUID primary key generated at the application level.

    Decision: Generate UUID in Python (not DB) so we know the ID
    before the INSERT — useful for event sourcing and optimistic locking.
    PostgreSQL's uuid-ossp extension is still used for DB-generated defaults
    as a fallback.
    """

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True,
    )


class SoftDeleteMixin:
    """
    Adds soft-delete capability to a model.

    Financial records must be retained for regulatory purposes.
    Use this mixin instead of hard DELETE operations.
    Queries should filter `WHERE deleted_at IS NULL` for active records.
    """

    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
        index=True,
    )

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    def soft_delete(self) -> None:
        self.deleted_at = datetime.now(UTC)
