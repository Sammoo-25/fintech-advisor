"""
Security primitives: JWT token management and password hashing.

Decision: We issue two token types:
- Access token (15 min): Short-lived, sent with every API request.
- Refresh token (7 days): Long-lived, stored in DB, used only to mint new access tokens.

This pattern lets us invalidate sessions server-side (by deleting the refresh token)
without requiring a blocklist for every access token — important at scale.

Password hashing uses bcrypt via passlib. bcrypt is deliberately slow (cost factor)
which makes offline dictionary attacks impractical.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import settings
from app.core.exceptions import InvalidTokenError, TokenExpiredError

# bcrypt cost factor 12 is the current industry recommendation.
# At 12, each hash takes ~250ms on modern hardware — acceptable for login,
# prohibitive for brute force.
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__rounds=12)


# ── Token payload types ────────────────────────────────────────────────────────

ACCESS_TOKEN_TYPE = "access"
REFRESH_TOKEN_TYPE = "refresh"


def create_access_token(
    subject: str,
    additional_claims: dict[str, Any] | None = None,
) -> str:
    """
    Create a short-lived JWT access token.

    Args:
        subject: The user ID (UUID string). Stored in the `sub` claim.
        additional_claims: Optional dict merged into the payload (e.g., roles).

    Returns:
        Encoded JWT string.
    """
    now = datetime.now(UTC)
    expire = now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    payload: dict[str, Any] = {
        "sub": subject,
        "iat": now,
        "exp": expire,
        "jti": str(uuid.uuid4()),  # JWT ID — unique per token, useful for future blocklist
        "type": ACCESS_TOKEN_TYPE,
    }

    if additional_claims:
        payload.update(additional_claims)

    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_refresh_token(subject: str) -> str:
    """
    Create a long-lived JWT refresh token.

    The refresh token's JTI is stored in the database. Logout invalidates
    it by deleting that DB record.
    """
    now = datetime.now(UTC)
    expire = now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

    payload: dict[str, Any] = {
        "sub": subject,
        "iat": now,
        "exp": expire,
        "jti": str(uuid.uuid4()),
        "type": REFRESH_TOKEN_TYPE,
    }

    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_token(token: str) -> dict[str, Any]:
    """
    Decode and validate a JWT. Raises typed exceptions on failure.

    Returns:
        The decoded payload dict.

    Raises:
        TokenExpiredError: If the token has passed its expiry.
        InvalidTokenError: If the token is malformed or has invalid signature.
    """
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
        )
        return payload
    except JWTError as e:
        if "expired" in str(e).lower():
            raise TokenExpiredError()
        raise InvalidTokenError()


def verify_access_token(token: str) -> str:
    """
    Decode an access token and return the subject (user ID).

    Raises:
        InvalidTokenError: If token type is not 'access'.
    """
    payload = decode_token(token)
    if payload.get("type") != ACCESS_TOKEN_TYPE:
        raise InvalidTokenError()
    sub = payload.get("sub")
    if not sub:
        raise InvalidTokenError()
    return str(sub)


def verify_refresh_token(token: str) -> tuple[str, str]:
    """
    Decode a refresh token and return (subject, jti).
    The JTI is used to look up and invalidate the session in the DB.

    Raises:
        InvalidTokenError: If token type is not 'refresh'.
    """
    payload = decode_token(token)
    if payload.get("type") != REFRESH_TOKEN_TYPE:
        raise InvalidTokenError()
    sub = payload.get("sub")
    jti = payload.get("jti")
    if not sub or not jti:
        raise InvalidTokenError()
    return str(sub), str(jti)


# ── Password helpers ───────────────────────────────────────────────────────────

def hash_password(plain_password: str) -> str:
    """Hash a plain-text password with bcrypt."""
    return pwd_context.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify a plain-text password against a bcrypt hash.
    Returns True if they match, False otherwise.
    Safe against timing attacks (passlib handles this).
    """
    return pwd_context.verify(plain_password, hashed_password)
