"""
FastAPI auth dependencies.

These are injected into endpoint function signatures using Depends().
They extract the JWT from the Authorization header, validate it,
and return the current user — or raise a typed exception.

Usage:
    @router.get("/me")
    async def get_me(user: User = Depends(get_current_user)):
        ...
"""

import uuid

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.security import verify_access_token
from app.db.session import get_db
from app.domains.users.models import User, UserRole, UserStatus
from app.domains.users.repository import UserRepository

# FastAPI's built-in bearer token extractor
# auto_error=False: we raise our own typed exception instead of FastAPI's default
bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Extract and validate the JWT bearer token.
    Returns the authenticated User.

    Raises:
        AuthenticationError: Missing, invalid, or expired token.
    """
    if not credentials:
        raise AuthenticationError("Authorization header missing")

    user_id_str = verify_access_token(credentials.credentials)

    try:
        user_id = uuid.UUID(user_id_str)
    except ValueError:
        raise AuthenticationError("Malformed token payload")

    repo = UserRepository(db)
    user = await repo.get_by_id(user_id)

    if not user:
        raise AuthenticationError("User not found")

    return user


async def get_current_active_user(
    user: User = Depends(get_current_user),
) -> User:
    """
    Same as get_current_user, plus verifies the account is ACTIVE.

    Raises:
        AuthenticationError: If account is suspended or deleted.
    """
    if user.status != UserStatus.ACTIVE:
        raise AuthenticationError("Account is not active")
    if user.deleted_at is not None:
        raise AuthenticationError("Account has been deleted")
    return user


async def require_admin(
    user: User = Depends(get_current_active_user),
) -> User:
    """
    Require the current user to have ADMIN role.

    Raises:
        AuthorizationError: If user is not an admin.
    """
    if user.role != UserRole.ADMIN:
        raise AuthorizationError("Admin role required")
    return user
