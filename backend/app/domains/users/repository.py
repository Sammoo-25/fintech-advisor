"""
User repository.

All database access for the user domain goes here.
Services call repository methods — never SQLAlchemy directly.

Decision: Repository pattern isolates DB access, making it easy to:
- Mock in unit tests without spinning up a real DB
- Swap the storage engine (e.g., from PostgreSQL to another store)
- Apply consistent query optimizations in one place
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.users.models import User, UserSession, UserStatus

logger = get_logger(__name__)


class UserRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ── User CRUD ──────────────────────────────────────────────────────────────

    async def create(
        self,
        email: str,
        hashed_password: str,
        full_name: str | None = None,
        timezone: str = "UTC",
        currency: str = "USD",
        country: str | None = None,
    ) -> User:
        user = User(
            email=email.lower().strip(),
            hashed_password=hashed_password,
            full_name=full_name,
            timezone=timezone,
            currency=currency,
            country=country,
        )
        self.db.add(user)
        await self.db.flush()  # Get the ID without committing
        logger.info("user_created", user_id=str(user.id))
        return user

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        result = await self.db.execute(
            select(User).where(
                and_(User.id == user_id, User.deleted_at.is_(None))
            )
        )
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        result = await self.db.execute(
            select(User).where(
                and_(
                    User.email == email.lower().strip(),
                    User.deleted_at.is_(None),
                )
            )
        )
        return result.scalar_one_or_none()

    async def get_by_telegram_id(self, telegram_id: str) -> User | None:
        result = await self.db.execute(
            select(User).where(
                and_(
                    User.telegram_id == telegram_id,
                    User.deleted_at.is_(None),
                )
            )
        )
        return result.scalar_one_or_none()

    async def update(self, user_id: uuid.UUID, **kwargs: object) -> User | None:
        # Filter out None values — don't overwrite fields with None unless explicit
        updates = {k: v for k, v in kwargs.items() if v is not None}
        if not updates:
            return await self.get_by_id(user_id)

        await self.db.execute(
            update(User)
            .where(User.id == user_id)
            .values(**updates)
        )
        return await self.get_by_id(user_id)

    async def update_password(self, user_id: uuid.UUID, hashed_password: str) -> None:
        await self.db.execute(
            update(User)
            .where(User.id == user_id)
            .values(hashed_password=hashed_password)
        )

    async def soft_delete(self, user_id: uuid.UUID) -> None:
        await self.db.execute(
            update(User)
            .where(User.id == user_id)
            .values(
                deleted_at=datetime.now(UTC),
                status=UserStatus.SUSPENDED,
            )
        )
        logger.warning("user_soft_deleted", user_id=str(user_id))

    async def email_exists(self, email: str) -> bool:
        result = await self.db.execute(
            select(User.id).where(
                and_(
                    User.email == email.lower().strip(),
                    User.deleted_at.is_(None),
                )
            )
        )
        return result.scalar_one_or_none() is not None

    # ── Session CRUD ───────────────────────────────────────────────────────────

    async def create_session(
        self,
        user_id: uuid.UUID,
        jti: str,
        expires_at: datetime,
        user_agent: str | None = None,
        ip_address: str | None = None,
        device_hint: str | None = None,
    ) -> UserSession:
        session = UserSession(
            user_id=user_id,
            jti=jti,
            expires_at=expires_at,
            user_agent=user_agent,
            ip_address=ip_address,
            device_hint=device_hint,
        )
        self.db.add(session)
        await self.db.flush()
        return session

    async def get_session_by_jti(self, jti: str) -> UserSession | None:
        result = await self.db.execute(
            select(UserSession).where(UserSession.jti == jti)
        )
        return result.scalar_one_or_none()

    async def delete_session_by_jti(self, jti: str) -> None:
        await self.db.execute(
            delete(UserSession).where(UserSession.jti == jti)
        )

    async def delete_all_sessions(self, user_id: uuid.UUID) -> None:
        await self.db.execute(
            delete(UserSession).where(UserSession.user_id == user_id)
        )

    async def get_user_sessions(self, user_id: uuid.UUID) -> list[UserSession]:
        result = await self.db.execute(
            select(UserSession)
            .where(
                and_(
                    UserSession.user_id == user_id,
                    UserSession.expires_at > datetime.now(UTC),
                )
            )
            .order_by(UserSession.created_at.desc())
        )
        return list(result.scalars().all())

    async def touch_session(self, jti: str) -> None:
        """Update last_used_at for an active session."""
        await self.db.execute(
            update(UserSession)
            .where(UserSession.jti == jti)
            .values(last_used_at=datetime.now(UTC))
        )

    async def cleanup_expired_sessions(self) -> int:
        """Remove expired sessions. Called by a scheduled Celery task."""
        result = await self.db.execute(
            delete(UserSession).where(UserSession.expires_at <= datetime.now(UTC))
        )
        count = result.rowcount
        if count:
            logger.info("expired_sessions_cleaned", count=count)
        return count
