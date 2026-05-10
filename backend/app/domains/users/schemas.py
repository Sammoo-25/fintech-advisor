"""
User domain Pydantic schemas.

Decision: Separate schemas for Request (input) and Response (output).
Never return the model directly — always serialize through a response schema.
This prevents accidental exposure of fields like hashed_password.

We use Pydantic v2's model_config for consistent behavior.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.domains.users.models import UserRole, UserStatus


# ── Base ───────────────────────────────────────────────────────────────────────

class UserBase(BaseModel):
    email: EmailStr
    full_name: str | None = Field(None, max_length=255)
    timezone: str = "UTC"
    currency: str = Field("USD", min_length=3, max_length=3, pattern="^[A-Z]{3}$")
    country: str | None = Field(None, min_length=2, max_length=2, pattern="^[A-Z]{2}$")


# ── Registration ───────────────────────────────────────────────────────────────

class UserRegisterRequest(UserBase):
    password: str = Field(..., min_length=8, max_length=128)
    confirm_password: str

    @field_validator("password")
    @classmethod
    def validate_password_strength(cls, v: str) -> str:
        errors = []
        if not any(c.isupper() for c in v):
            errors.append("at least one uppercase letter")
        if not any(c.islower() for c in v):
            errors.append("at least one lowercase letter")
        if not any(c.isdigit() for c in v):
            errors.append("at least one digit")
        if len(v) < 8:
            errors.append("minimum 8 characters")
        if errors:
            raise ValueError(f"Password must contain: {', '.join(errors)}")
        return v

    @model_validator(mode="after")
    def passwords_match(self) -> "UserRegisterRequest":
        if self.password != self.confirm_password:
            raise ValueError("Passwords do not match")
        return self


# ── Auth ───────────────────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds until access token expires


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


# ── User Profile ───────────────────────────────────────────────────────────────

class UserResponse(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str | None
    role: UserRole
    status: UserStatus
    is_email_verified: bool
    timezone: str
    currency: str
    country: str | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class UserUpdateRequest(BaseModel):
    full_name: str | None = Field(None, max_length=255)
    timezone: str | None = None
    currency: str | None = Field(None, min_length=3, max_length=3, pattern="^[A-Z]{3}$")
    country: str | None = Field(None, min_length=2, max_length=2, pattern="^[A-Z]{2}$")


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=8, max_length=128)
    confirm_new_password: str

    @model_validator(mode="after")
    def passwords_match(self) -> "ChangePasswordRequest":
        if self.new_password != self.confirm_new_password:
            raise ValueError("New passwords do not match")
        return self


# ── Session ────────────────────────────────────────────────────────────────────

class UserSessionResponse(BaseModel):
    id: uuid.UUID
    device_hint: str | None
    ip_address: str | None
    last_used_at: datetime | None
    expires_at: datetime
    created_at: datetime

    model_config = {"from_attributes": True}
