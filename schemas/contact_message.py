"""Pydantic schemas for /contact email-support endpoints."""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, EmailStr, Field


class ContactMessageCreateRequest(BaseModel):
    """Public payload submitted from /contact."""

    name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    subject: str = Field(..., min_length=2, max_length=200)
    message: str = Field(..., min_length=2, max_length=4000)


class ContactReplyRequest(BaseModel):
    """Admin payload to send an email reply via Resend."""

    message: str = Field(..., min_length=1, max_length=4000)


class ContactStatusUpdateRequest(BaseModel):
    """Admin payload to close or reopen a contact message."""

    status: Literal["new", "replied", "closed"]


class ContactReplyResponse(BaseModel):
    """Serialized admin email reply."""

    id: str
    admin_name: str
    admin_email: Optional[str] = None
    body: str
    sent_at: datetime


class ContactMessageResponse(BaseModel):
    """Serialized contact (email support) message."""

    id: str
    reference_code: str
    name: str
    email: str
    subject: str
    message: str
    status: str
    replies: List[ContactReplyResponse]
    created_at: datetime
    updated_at: datetime
    closed_at: Optional[datetime] = None
    closed_by: Optional[str] = None


class ContactMessageListResponse(BaseModel):
    """Paginated list of contact messages for admin panel."""

    total: int
    results: List[ContactMessageResponse]
