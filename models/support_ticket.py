"""Support ticket document model using Beanie ODM."""

import uuid
from datetime import datetime
from typing import List, Optional

from beanie import Document
from pydantic import BaseModel, EmailStr, Field


class TicketMessage(BaseModel):
    """A single message within a support ticket conversation."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    sender_role: str = Field(..., pattern="^(user|admin)$")
    sender_name: str
    sender_email: Optional[str] = None
    body: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class SupportTicket(Document):
    """Support ticket submitted via /contact or user panel."""

    ticket_number: str = Field(..., index=True)
    user_id: Optional[str] = Field(default=None, index=True)
    name: str
    email: EmailStr = Field(..., index=True)
    subject: str
    # "open" (awaiting admin), "answered" (admin replied), "closed" (closed by admin)
    status: str = Field(default="open", index=True)
    messages: List[TicketMessage] = Field(default_factory=list)

    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    closed_at: Optional[datetime] = None
    closed_by: Optional[str] = None

    class Settings:
        name = "support_tickets"
        indexes = [
            "ticket_number",
            "user_id",
            "email",
            "status",
            "updated_at",
        ]
