"""
User profile endpoints.

These endpoints operate on the authenticated user's own data.
Admin endpoints (listing all users, suspending accounts) are not included
in Phase 1 — they will be added when the admin panel is built.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.dependencies.auth import get_current_active_user
from app.api.v1.dependencies.database import get_db
from app.domains.users.models import User
from app.domains.users.schemas import (
    ChangePasswordRequest,
    UserResponse,
    UserUpdateRequest,
)
from app.domains.users.service import UserService

router = APIRouter(prefix="/users", tags=["Users"])


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Get current user profile",
)
async def get_me(
    current_user: User = Depends(get_current_active_user),
) -> UserResponse:
    """Return the authenticated user's profile."""
    return UserResponse.model_validate(current_user)


@router.patch(
    "/me",
    response_model=UserResponse,
    summary="Update current user profile",
)
async def update_profile(
    data: UserUpdateRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> UserResponse:
    """Update profile fields. Only provided fields are updated (PATCH semantics)."""
    service = UserService(db)
    updated = await service.update_profile(user_id=current_user.id, data=data)
    return UserResponse.model_validate(updated)


@router.post(
    "/me/change-password",
    status_code=204,
    summary="Change password",
)
async def change_password(
    data: ChangePasswordRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """
    Change the authenticated user's password.
    All other sessions are invalidated for security.
    """
    service = UserService(db)
    await service.change_password(
        user_id=current_user.id,
        current_password=data.current_password,
        new_password=data.new_password,
    )
