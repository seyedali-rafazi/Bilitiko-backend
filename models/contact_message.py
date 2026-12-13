"""Contact (email support) message model using Beanie ODM."""

import uuid
from datetime import datetime
from typing import List, Optional

from beanie import Document
from pydantic import BaseModel, EmailStr, Field


class ContactReply(BaseModel):
    """An email reply sent by an admin to a contact message."""

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    admin_name: str
    admin_email: Optional[str] = None
    body: str
    sent_at: datetime = Field(default_factory=datetime.utcnow)


class ContactMessage(Document):
    """Email support message submitted from /contact."""

    reference_code: str = Field(..., index=True)
    name: str
    email: EmailStr = Field(..., index=True)
    subject: str
    message: str
    # "new" (awaiting email reply), "replied" (admin sent email reply), "closed"
    status: str = Field(default="new", index=True)
    replies: List[ContactReply] = Field(default_factory=list)

    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    closed_at: Optional[datetime] = None
    closed_by: Optional[str] = None

    class Settings:
        name = "contact_messages"
        indexes = [
            "reference_code",
            "email",
            "status",
            "updated_at",
        ]
