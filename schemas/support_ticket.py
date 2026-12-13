"""Pydantic schemas for support ticket endpoints."""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, EmailStr, Field


class TicketCreateRequest(BaseModel):
    """Payload to create a new support ticket from /contact."""

    name: str = Field(..., min_length=2, max_length=120)
    email: EmailStr
    subject: str = Field(..., min_length=2, max_length=200)
    message: str = Field(..., min_length=2, max_length=4000)


class TicketReplyRequest(BaseModel):
    """Payload to append a reply message to an existing support ticket."""

    message: str = Field(..., min_length=1, max_length=4000)


class TicketStatusUpdateRequest(BaseModel):
    """Payload for admins to update a ticket's status (close / reopen)."""

    status: Literal["open", "answered", "closed"]


class TicketMessageResponse(BaseModel):
    """Serialized support ticket message."""

    id: str
    sender_role: str
    sender_name: str
    sender_email: Optional[str] = None
    body: str
    created_at: datetime


class SupportTicketResponse(BaseModel):
    """Serialized support ticket with full conversation thread."""

    id: str
    ticket_number: str
    user_id: Optional[str] = None
    name: str
    email: str
    subject: str
    status: str
    messages: List[TicketMessageResponse]
    created_at: datetime
    updated_at: datetime
    closed_at: Optional[datetime] = None
    closed_by: Optional[str] = None


class SupportTicketListResponse(BaseModel):
    """Paginated list of support tickets."""

    total: int
    results: List[SupportTicketResponse]
