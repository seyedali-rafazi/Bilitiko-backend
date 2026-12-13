"""Email support (/contact) API endpoints — completely separate from user tickets."""

import re
import secrets
from datetime import datetime
from typing import Optional

from beanie import PydanticObjectId
from core.email import send_contact_reply_email
from core.security import get_current_admin, verify_csrf
from fastapi import APIRouter, Depends, HTTPException, Query, status
from models.contact_message import ContactMessage, ContactReply
from models.user import User
from schemas.contact_message import (
    ContactMessageCreateRequest,
    ContactMessageListResponse,
    ContactMessageResponse,
    ContactReplyRequest,
    ContactReplyResponse,
    ContactStatusUpdateRequest,
)

router = APIRouter()


def _generate_reference_code() -> str:
    """Generate a unique contact reference code like MSG-482910."""
    return f"MSG-{secrets.randbelow(900_000) + 100_000}"


def _serialize_contact(item: ContactMessage) -> ContactMessageResponse:
    return ContactMessageResponse(
        id=str(item.id),
        reference_code=item.reference_code,
        name=item.name,
        email=str(item.email),
        subject=item.subject,
        message=item.message,
        status=item.status,
        replies=[
            ContactReplyResponse(
                id=r.id,
                admin_name=r.admin_name,
                admin_email=r.admin_email,
                body=r.body,
                sent_at=r.sent_at,
            )
            for r in item.replies
        ],
        created_at=item.created_at,
        updated_at=item.updated_at,
        closed_at=item.closed_at,
        closed_by=item.closed_by,
    )


async def _get_contact_or_404(message_id: str) -> ContactMessage:
    try:
        oid = PydanticObjectId(message_id)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Contact message not found"
        )
    item = await ContactMessage.get(oid)
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Contact message not found"
        )
    return item


@router.post(
    "/messages",
    response_model=ContactMessageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_contact_message(payload: ContactMessageCreateRequest):
    """Submit an email-support message from /contact (for both guests and logged-in users)."""
    now = datetime.utcnow()
    ref_code = _generate_reference_code()
    while await ContactMessage.find_one(ContactMessage.reference_code == ref_code):
        ref_code = _generate_reference_code()

    item = ContactMessage(
        reference_code=ref_code,
        name=payload.name.strip(),
        email=payload.email.strip().lower(),
        subject=payload.subject.strip(),
        message=payload.message.strip(),
        status="new",
        replies=[],
        created_at=now,
        updated_at=now,
    )
    await item.insert()
    return _serialize_contact(item)


# ─── Admin Endpoints ──────────────────────────────────────────────────────────


@router.get("/admin/messages", response_model=ContactMessageListResponse)
async def admin_list_contact_messages(
    search: Optional[str] = Query(default=None),
    msg_status: Optional[str] = Query(default=None, alias="status"),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    _admin: User = Depends(get_current_admin),
):
    """List all email-support messages from /contact for the admin panel."""
    query: dict = {}
    if msg_status in ("new", "replied", "closed"):
        query["status"] = msg_status

    if search and search.strip():
        pattern = re.escape(search.strip())
        regex = {"$regex": pattern, "$options": "i"}
        query["$or"] = [
            {"reference_code": regex},
            {"subject": regex},
            {"name": regex},
            {"email": regex},
        ]

    total = await ContactMessage.find(query).count()
    items = (
        await ContactMessage.find(query)
        .sort(-ContactMessage.updated_at)
        .skip(skip)
        .limit(limit)
        .to_list()
    )
    return ContactMessageListResponse(
        total=total,
        results=[_serialize_contact(item) for item in items],
    )


@router.post(
    "/admin/messages/{message_id}/reply",
    response_model=ContactMessageResponse,
)
async def admin_reply_contact_message(
    message_id: str,
    payload: ContactReplyRequest,
    current_admin: User = Depends(get_current_admin),
    _csrf: None = Depends(verify_csrf),
):
    """Send an email reply via Resend to a /contact message and record it in MongoDB."""
    item = await _get_contact_or_404(message_id)

    if item.status == "closed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This contact message is closed",
        )

    admin_name = current_admin.get_full_name().strip() or "پشتیبانی بیلیتیکو"
    reply_body = payload.message.strip()

    # Send email via Resend first so the admin knows immediately if email delivery fails
    await send_contact_reply_email(
        to_email=str(item.email),
        user_name=item.name,
        reference_code=item.reference_code,
        subject=item.subject,
        reply_body=reply_body,
        admin_name=admin_name,
    )

    now = datetime.utcnow()
    item.replies.append(
        ContactReply(
            admin_name=admin_name,
            admin_email=str(current_admin.email),
            body=reply_body,
            sent_at=now,
        )
    )
    item.status = "replied"
    item.updated_at = now
    await item.save()
    return _serialize_contact(item)


@router.patch(
    "/admin/messages/{message_id}/status",
    response_model=ContactMessageResponse,
)
async def admin_update_contact_status(
    message_id: str,
    payload: ContactStatusUpdateRequest,
    current_admin: User = Depends(get_current_admin),
    _csrf: None = Depends(verify_csrf),
):
    """Close or reopen a /contact email-support message."""
    item = await _get_contact_or_404(message_id)
    now = datetime.utcnow()

    item.status = payload.status
    item.updated_at = now
    if payload.status == "closed":
        item.closed_at = now
        item.closed_by = current_admin.get_full_name().strip() or str(
            current_admin.email
        )
    else:
        item.closed_at = None
        item.closed_by = None

    await item.save()
    return _serialize_contact(item)
