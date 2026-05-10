"""
Authentication endpoints.

All endpoints are rate-limited with the strict auth limiter (10 req/min)
to prevent brute force attacks.
"""

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.dependencies.auth import get_current_active_user
from app.api.v1.dependencies.database import get_db
from app.api.v1.dependencies.rate_limit import auth_rate_limit
from app.core.security import verify_refresh_token
from app.domains.users.models import User
from app.domains.users.schemas import (
    AccessTokenResponse,
    LoginRequest,
    RefreshTokenRequest,
    TokenResponse,
    UserRegisterRequest,
    UserResponse,
    UserSessionResponse,
)
from app.domains.users.service import UserService

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=201,
    summary="Register a new user",
)
async def register(
    data: UserRegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(auth_rate_limit),
) -> TokenResponse:
    """
    Create a new user account.

    Returns JWT access and refresh tokens on success.
    The access token (15 min) is used in Authorization headers.
    The refresh token (7 days) is used to get new access tokens.
    """
    service = UserService(db)
    ip = request.client.host if request.client else None
    _, tokens = await service.register(data, ip_address=ip)
    return tokens


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Login with email and password",
)
async def login(
    data: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(auth_rate_limit),
) -> TokenResponse:
    """
    Authenticate with email/password. Returns access + refresh tokens.
    """
    service = UserService(db)
    user_agent = request.headers.get("User-Agent")
    ip = request.client.host if request.client else None
    _, tokens = await service.login(
        email=data.email,
        password=data.password,
        user_agent=user_agent,
        ip_address=ip,
    )
    return tokens


@router.post(
    "/refresh",
    response_model=AccessTokenResponse,
    summary="Refresh access token",
)
async def refresh_token(
    data: RefreshTokenRequest,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(auth_rate_limit),
) -> AccessTokenResponse:
    """
    Exchange a valid refresh token for a new access token.
    Implements refresh token rotation — the old refresh token is invalidated.
    """
    service = UserService(db)
    tokens = await service.refresh_access_token(data.refresh_token)
    return AccessTokenResponse(
        access_token=tokens.access_token,
        token_type=tokens.token_type,
        expires_in=tokens.expires_in,
    )


@router.post(
    "/logout",
    status_code=204,
    summary="Logout from current device",
)
async def logout(
    data: RefreshTokenRequest,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """
    Invalidate the current session's refresh token.
    The access token remains valid until it naturally expires (max 15 min).
    """
    _, jti = verify_refresh_token(data.refresh_token)
    service = UserService(db)
    await service.logout(jti=jti, user_id=current_user.id)
    return Response(status_code=204)


@router.post(
    "/logout-all",
    status_code=204,
    summary="Logout from all devices",
)
async def logout_all(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Invalidate all refresh tokens for this user."""
    service = UserService(db)
    await service.logout_all(user_id=current_user.id)
    return Response(status_code=204)


@router.get(
    "/sessions",
    response_model=list[UserSessionResponse],
    summary="List active sessions",
)
async def list_sessions(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> list[UserSessionResponse]:
    """List all active sessions for the authenticated user."""
    service = UserService(db)
    sessions = await service.get_sessions(current_user.id)
    return [UserSessionResponse.model_validate(s) for s in sessions]
