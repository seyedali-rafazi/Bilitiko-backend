"""User schemas for request/response validation."""

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, EmailStr, Field


class UserBase(BaseModel):
    """Base user schema."""

    email: EmailStr
    phone: Optional[str] = None
    first_name: str
    last_name: str


class UserCreate(UserBase):
    """User creation schema."""

    password: str = Field(min_length=8)


class UserUpdate(BaseModel):
    """User update schema."""

    phone: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None


class UserResponse(UserBase):
    """User response schema."""

    id: str
    role: int = Field(default=2, ge=0, le=2)
    is_active: bool
    is_email_verified: bool = True
    is_staff: bool
    is_superuser: bool
    date_joined: datetime
    last_login: Optional[datetime] = None
    # Echoed on login/refresh/me so cross-origin frontends can send
    # X-CSRF-Token (the csrf_token cookie lives on the API host).
    csrf_token: Optional[str] = None

    class Config:
        from_attributes = True


class AdminUserItem(UserBase):
    """User representation returned in the admin monitoring panel."""

    id: str
    role: int = Field(default=2, ge=0, le=2)
    is_active: bool
    auth_provider: str = "local"
    date_joined: datetime
    last_login: Optional[datetime] = None
    bookings_count: int = 0
    total_spent: float = 0.0


class AdminUserRoleUpdate(BaseModel):
    """Payload for promoting a user to admin (1) or demoting admin to user (2)."""

    role: int = Field(..., ge=1, le=2)


class AdminUserStatusUpdate(BaseModel):
    """Payload for activating or deactivating a user account."""

    is_active: bool


class UserLogin(BaseModel):
    """User login schema."""

    email: EmailStr
    password: str


class GoogleAuthRequest(BaseModel):
    """Google OAuth authorization-code exchange payload."""

    code: str = Field(min_length=1)
    redirect_uri: str = Field(min_length=1)


class VerifyOtpRequest(BaseModel):
    """Payload for verifying a 6-digit email OTP code."""

    email: EmailStr
    code: str = Field(min_length=6, max_length=6)


class ResendOtpRequest(BaseModel):
    """Payload for requesting a fresh email OTP code."""

    email: EmailStr


class OtpSentResponse(BaseModel):
    """Response returned when an OTP verification email is dispatched."""

    detail: str
    cooldown_seconds: int


class Token(BaseModel):
    """Token response schema."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class TokenData(BaseModel):
    """Token data schema."""

    email: Optional[str] = None


# Made with Bob
