"""
User service — business logic layer.

Services orchestrate repositories and enforce business rules.
They never touch HTTP (no Request/Response objects).
They raise domain exceptions (not HTTPException).
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.core.logging import get_logger
from app.core.security import (
    create_access_token,
    create_refresh_token,
    hash_password,
    verify_password,
    verify_refresh_token,
)
from app.domains.users.models import User, UserSession, UserStatus
from app.domains.users.repository import UserRepository
from app.domains.users.schemas import (
    TokenResponse,
    UserRegisterRequest,
    UserUpdateRequest,
)

logger = get_logger(__name__)


class UserService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repo = UserRepository(db)

    async def register(
        self,
        data: UserRegisterRequest,
        ip_address: str | None = None,
    ) -> tuple[User, TokenResponse]:
        """
        Register a new user and return them along with auth tokens.

        Raises:
            ConflictError: If the email is already registered.
        """
        if await self.repo.email_exists(data.email):
            raise ConflictError("Email already registered", field="email")

        user = await self.repo.create(
            email=data.email,
            hashed_password=hash_password(data.password),
            full_name=data.full_name,
            timezone=data.timezone,
            currency=data.currency,
            country=data.country,
        )

        tokens = await self._create_tokens(user, ip_address=ip_address)
        logger.info("user_registered", user_id=str(user.id), email=user.email)
        return user, tokens

    async def login(
        self,
        email: str,
        password: str,
        user_agent: str | None = None,
        ip_address: str | None = None,
    ) -> tuple[User, TokenResponse]:
        """
        Authenticate user with email/password.

        Raises:
            AuthenticationError: Invalid credentials or inactive account.
        """
        user = await self.repo.get_by_email(email)

        # Use the same error message for "not found" and "wrong password"
        # to prevent user enumeration attacks
        if not user or not verify_password(password, user.hashed_password):
            logger.warning("login_failed", email=email, reason="invalid_credentials")
            raise AuthenticationError("Invalid email or password")

        if user.status != UserStatus.ACTIVE:
            logger.warning("login_failed", email=email, reason="account_inactive", status=user.status)
            raise AuthenticationError("Account is not active")

        tokens = await self._create_tokens(user, user_agent=user_agent, ip_address=ip_address)
        logger.info("user_logged_in", user_id=str(user.id))
        return user, tokens

    async def refresh_access_token(self, refresh_token: str) -> TokenResponse:
        """
        Exchange a valid refresh token for a new access token.
        Implements refresh token rotation — old token is invalidated, new one issued.

        Raises:
            AuthenticationError: Invalid or expired refresh token.
        """
        try:
            user_id_str, jti = verify_refresh_token(refresh_token)
        except Exception:
            raise AuthenticationError("Invalid refresh token")

        # Verify the session still exists in the DB
        session = await self.repo.get_session_by_jti(jti)
        if not session:
            # Token replay attempt — the session was already invalidated
            logger.warning("refresh_token_replay_attempt", jti=jti)
            raise AuthenticationError("Session not found or expired")

        if session.expires_at < datetime.now(UTC):
            await self.repo.delete_session_by_jti(jti)
            raise AuthenticationError("Session has expired. Please log in again.")

        user = await self.repo.get_by_id(uuid.UUID(user_id_str))
        if not user or user.status != UserStatus.ACTIVE:
            raise AuthenticationError("Account is not active")

        # Rotation: delete old session, create new one
        await self.repo.delete_session_by_jti(jti)
        tokens = await self._create_tokens(
            user,
            ip_address=session.ip_address,
            device_hint=session.device_hint,
        )

        logger.info("token_refreshed", user_id=str(user.id))
        return tokens

    async def logout(self, jti: str, user_id: uuid.UUID) -> None:
        """Invalidate a specific session (logout from current device)."""
        await self.repo.delete_session_by_jti(jti)
        logger.info("user_logged_out", user_id=str(user_id))

    async def logout_all(self, user_id: uuid.UUID) -> None:
        """Invalidate all sessions for a user (logout from all devices)."""
        await self.repo.delete_all_sessions(user_id)
        logger.info("user_logged_out_all_devices", user_id=str(user_id))

    async def get_user(self, user_id: uuid.UUID) -> User:
        """
        Raises:
            NotFoundError: If the user doesn't exist.
        """
        user = await self.repo.get_by_id(user_id)
        if not user:
            raise NotFoundError("User", user_id)
        return user

    async def update_profile(
        self,
        user_id: uuid.UUID,
        data: UserUpdateRequest,
    ) -> User:
        user = await self.get_user(user_id)
        updated = await self.repo.update(
            user_id,
            full_name=data.full_name,
            timezone=data.timezone,
            currency=data.currency,
            country=data.country,
        )
        if not updated:
            raise NotFoundError("User", user_id)
        return updated

    async def change_password(
        self,
        user_id: uuid.UUID,
        current_password: str,
        new_password: str,
    ) -> None:
        user = await self.get_user(user_id)

        if not verify_password(current_password, user.hashed_password):
            raise ValidationError("Current password is incorrect", field="current_password")

        await self.repo.update_password(user_id, hash_password(new_password))
        # Invalidate all other sessions for security
        await self.repo.delete_all_sessions(user_id)
        logger.info("password_changed", user_id=str(user_id))

    async def get_sessions(self, user_id: uuid.UUID) -> list[UserSession]:
        return await self.repo.get_user_sessions(user_id)

    # ── Private helpers ────────────────────────────────────────────────────────

    async def _create_tokens(
        self,
        user: User,
        user_agent: str | None = None,
        ip_address: str | None = None,
        device_hint: str | None = None,
    ) -> TokenResponse:
        """
        Issue access + refresh tokens and persist the session.
        Internal method — always go through login/register/refresh.
        """
        access_token = create_access_token(
            subject=str(user.id),
            additional_claims={"role": user.role.value, "email": user.email},
        )
        refresh_token = create_refresh_token(subject=str(user.id))

        # Extract JTI from refresh token to store in DB
        from app.core.security import decode_token
        refresh_payload = decode_token(refresh_token)
        jti = refresh_payload["jti"]

        expires_at = datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
        await self.repo.create_session(
            user_id=user.id,
            jti=jti,
            expires_at=expires_at,
            user_agent=user_agent,
            ip_address=ip_address,
            device_hint=device_hint,
        )

        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer",
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        )
