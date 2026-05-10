"""
User domain models.

User: Core authentication entity.
UserSession: Tracks refresh tokens for server-side session invalidation.

Decision: Storing refresh token JTIs in the DB (UserSession) lets us
implement logout and "logout from all devices" without a token blocklist.
The access token remains stateless — we only hit the DB on refresh.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin


class UserRole(str, enum.Enum):
    USER = "user"
    ADMIN = "admin"


class UserStatus(str, enum.Enum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    PENDING_VERIFICATION = "pending_verification"


class User(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """
    Core user entity. Stores authentication credentials and basic profile.
    Financial data lives in FinancialProfile (separate domain, separate table).
    """

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        nullable=False,
        index=True,
    )
    hashed_password: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole, name="user_role_enum"),
        default=UserRole.USER,
        nullable=False,
    )
    status: Mapped[UserStatus] = mapped_column(
        Enum(UserStatus, name="user_status_enum"),
        default=UserStatus.ACTIVE,
        nullable=False,
        index=True,
    )
    is_email_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Channel identifiers for integrations (Phase 5)
    telegram_id: Mapped[str | None] = mapped_column(String(50), unique=True, nullable=True)

    # Locale
    timezone: Mapped[str] = mapped_column(String(50), default="UTC", nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)  # ISO 3166-1 alpha-2

    # Relationships
    sessions: Mapped[list["UserSession"]] = relationship(
        "UserSession",
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="select",
    )

    __table_args__ = (
        Index("ix_users_email_status", "email", "status"),
        Index("ix_users_telegram_id", "telegram_id", postgresql_where=mapped_column("telegram_id").isnot(None)),
    )

    def __repr__(self) -> str:
        return f"<User id={self.id} email={self.email} role={self.role}>"


class UserSession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Tracks active refresh tokens.

    One row = one active session (device/browser).
    Logout deletes this row, preventing refresh token reuse.
    "Logout everywhere" deletes all rows for a user.
    """

    __tablename__ = "user_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # The JTI from the refresh token — used to look up and invalidate sessions
    jti: Mapped[str] = mapped_column(String(36), unique=True, nullable=False, index=True)

    # Informational: track where the session came from
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)  # IPv6 max length
    device_hint: Mapped[str | None] = mapped_column(String(100), nullable=True)

    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationship back to user
    user: Mapped["User"] = relationship("User", back_populates="sessions")

    __table_args__ = (
        Index("ix_sessions_user_id_expires", "user_id", "expires_at"),
    )

    def __repr__(self) -> str:
        return f"<UserSession id={self.id} user_id={self.user_id} jti={self.jti}>"
