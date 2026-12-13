"""User model using Beanie ODM."""

from datetime import datetime
from enum import IntEnum
from typing import Optional
from beanie import Document
from pydantic import EmailStr, Field
import bcrypt


class UserRole(IntEnum):
    """Numeric user roles stored in MongoDB:
    0 = Super Admin, 1 = Admin, 2 = Regular User.
    """

    SUPER_ADMIN = 0
    ADMIN = 1
    USER = 2


class User(Document):
    """User document model."""

    email: EmailStr = Field(unique=True, index=True)
    phone: Optional[str] = None
    first_name: str
    last_name: str
    hashed_password: str = ""
    google_id: Optional[str] = None
    auth_provider: str = "local"

    # 0 = Super Admin, 1 = Admin, 2 = Regular User
    role: int = Field(default=UserRole.USER, ge=0, le=2)

    is_active: bool = True
    is_email_verified: bool = True
    is_staff: bool = False
    is_superuser: bool = False

    email_otp_hash: Optional[str] = None
    email_otp_expires_at: Optional[datetime] = None
    email_otp_sent_at: Optional[datetime] = None
    email_otp_attempts: int = 0

    date_joined: datetime = Field(default_factory=datetime.utcnow)
    last_login: Optional[datetime] = None

    class Settings:
        name = "users"
        indexes = [
            "email",
            "role",
        ]

    def get_effective_role(self) -> int:
        """Return effective numeric role (0=Super Admin, 1=Admin, 2=User).

        Maintains backwards compatibility with legacy records that only had
        `is_superuser` / `is_staff` flags set.
        """
        if self.role == UserRole.SUPER_ADMIN or self.is_superuser:
            return int(UserRole.SUPER_ADMIN)
        if self.role == UserRole.ADMIN or self.is_staff:
            return int(UserRole.ADMIN)
        return int(UserRole.USER)

    def set_role(self, new_role: int) -> None:
        """Set numeric role and keep legacy boolean flags in sync."""
        role_val = int(UserRole(new_role))
        self.role = role_val
        self.is_superuser = role_val == UserRole.SUPER_ADMIN
        self.is_staff = role_val in (UserRole.SUPER_ADMIN, UserRole.ADMIN)

    def verify_password(self, plain_password: str) -> bool:
        """Verify a password against the hash."""
        if not self.hashed_password:
            return False
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            self.hashed_password.encode("utf-8"),
        )

    @staticmethod
    def get_password_hash(password: str) -> str:
        """Generate password hash."""
        return bcrypt.hashpw(
            password.encode("utf-8"),
            bcrypt.gensalt(),
        ).decode("utf-8")

    def get_full_name(self) -> str:
        """Return the user's full name."""
        return f"{self.first_name} {self.last_name}"

    def get_short_name(self) -> str:
        """Return the user's first name."""
        return self.first_name

    class Config:
        json_schema_extra = {
            "example": {
                "email": "user@example.com",
                "phone": "+1234567890",
                "first_name": "John",
                "last_name": "Doe",
                "role": 2,
                "is_active": True,
                "is_staff": False,
                "is_superuser": False,
            }
        }


# Made with Bob
