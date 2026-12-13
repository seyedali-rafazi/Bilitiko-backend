"""Support ticket API endpoints for /contact, user profile, and admin panel."""

import re
import secrets
from datetime import datetime
from typing import Optional

from beanie import PydanticObjectId
from core.security import (
    get_current_active_user,
    get_current_admin,
    get_optional_user,
    verify_csrf,
)
from fastapi import APIRouter, Depends, HTTPException, Query, status
from models.support_ticket import SupportTicket, TicketMessage
from models.user import User, UserRole
from schemas.support_ticket import (
    SupportTicketListResponse,
    SupportTicketResponse,
    TicketCreateRequest,
    TicketMessageResponse,
    TicketReplyRequest,
    TicketStatusUpdateRequest,
)

router = APIRouter()


def _generate_ticket_number() -> str:
    """Generate a human-friendly unique ticket number like TK-482910."""
    return f"TK-{secrets.randbelow(900_000) + 100_000}"


def _serialize_ticket(ticket: SupportTicket) -> SupportTicketResponse:
    return SupportTicketResponse(
        id=str(ticket.id),
        ticket_number=ticket.ticket_number,
        user_id=ticket.user_id,
        name=ticket.name,
        email=str(ticket.email),
        subject=ticket.subject,
        status=ticket.status,
        messages=[
            TicketMessageResponse(
                id=m.id,
                sender_role=m.sender_role,
                sender_name=m.sender_name,
                sender_email=m.sender_email,
                body=m.body,
                created_at=m.created_at,
            )
            for m in ticket.messages
        ],
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        closed_at=ticket.closed_at,
        closed_by=ticket.closed_by,
    )


async def _get_ticket_or_404(ticket_id: str) -> SupportTicket:
    try:
        oid = PydanticObjectId(ticket_id)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found"
        )
    ticket = await SupportTicket.get(oid)
    if not ticket:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found"
        )
    return ticket


@router.post(
    "/tickets",
    response_model=SupportTicketResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_support_ticket(
    payload: TicketCreateRequest,
    current_user: Optional[User] = Depends(get_optional_user),
):
    """Create a new support ticket from /contact (works for both guests and logged-in users)."""
    normalized_email = payload.email.strip().lower()
    user_id: Optional[str] = str(current_user.id) if current_user else None

    # If guest entered an email belonging to an existing account, link it automatically
    if not user_id:
        matched_user = await User.find_one(User.email == normalized_email)
        if matched_user:
            user_id = str(matched_user.id)

    now = datetime.utcnow()
    ticket_number = _generate_ticket_number()
    while await SupportTicket.find_one(SupportTicket.ticket_number == ticket_number):
        ticket_number = _generate_ticket_number()

    initial_message = TicketMessage(
        sender_role="user",
        sender_name=payload.name.strip(),
        sender_email=normalized_email,
        body=payload.message.strip(),
        created_at=now,
    )

    ticket = SupportTicket(
        ticket_number=ticket_number,
        user_id=user_id,
        name=payload.name.strip(),
        email=normalized_email,
        subject=payload.subject.strip(),
        status="open",
        messages=[initial_message],
        created_at=now,
        updated_at=now,
    )
    await ticket.insert()
    return _serialize_ticket(ticket)


@router.get("/my-tickets", response_model=SupportTicketListResponse)
async def list_my_tickets(
    current_user: User = Depends(get_current_active_user),
):
    """Return all support tickets belonging to the current authenticated user."""
    normalized_email = str(current_user.email).strip().lower()
    query = {
        "$or": [
            {"user_id": str(current_user.id)},
            {"email": normalized_email},
        ]
    }
    tickets = (
        await SupportTicket.find(query)
        .sort(-SupportTicket.updated_at)
        .to_list()
    )
    return SupportTicketListResponse(
        total=len(tickets),
        results=[_serialize_ticket(t) for t in tickets],
    )


@router.post("/tickets/{ticket_id}/reply", response_model=SupportTicketResponse)
async def user_reply_ticket(
    ticket_id: str,
    payload: TicketReplyRequest,
    current_user: User = Depends(get_current_active_user),
    _csrf: None = Depends(verify_csrf),
):
    """Append a user reply to their own support ticket."""
    ticket = await _get_ticket_or_404(ticket_id)

    is_owner = (
        ticket.user_id == str(current_user.id)
        or str(ticket.email).strip().lower() == str(current_user.email).strip().lower()
    )
    is_admin = current_user.get_effective_role() in (
        UserRole.SUPER_ADMIN,
        UserRole.ADMIN,
    )
    if not is_owner and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this ticket",
        )

    if ticket.status == "closed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This ticket is closed",
        )

    now = datetime.utcnow()
    ticket.messages.append(
        TicketMessage(
            sender_role="user",
            sender_name=current_user.get_full_name().strip() or ticket.name,
            sender_email=str(current_user.email),
            body=payload.message.strip(),
            created_at=now,
        )
    )
    ticket.status = "open"
    ticket.updated_at = now
    await ticket.save()
    return _serialize_ticket(ticket)


# ─── Admin Endpoints ──────────────────────────────────────────────────────────


@router.get("/admin/tickets", response_model=SupportTicketListResponse)
async def admin_list_tickets(
    search: Optional[str] = Query(default=None),
    ticket_status: Optional[str] = Query(default=None, alias="status"),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    _admin: User = Depends(get_current_admin),
):
    """List all support tickets for admins with optional search and status filter."""
    query: dict = {}
    if ticket_status in ("open", "answered", "closed"):
        query["status"] = ticket_status

    if search and search.strip():
        pattern = re.escape(search.strip())
        regex = {"$regex": pattern, "$options": "i"}
        query["$or"] = [
            {"ticket_number": regex},
            {"subject": regex},
            {"name": regex},
            {"email": regex},
        ]

    total = await SupportTicket.find(query).count()
    tickets = (
        await SupportTicket.find(query)
        .sort(-SupportTicket.updated_at)
        .skip(skip)
        .limit(limit)
        .to_list()
    )
    return SupportTicketListResponse(
        total=total,
        results=[_serialize_ticket(t) for t in tickets],
    )


@router.post("/admin/tickets/{ticket_id}/reply", response_model=SupportTicketResponse)
async def admin_reply_ticket(
    ticket_id: str,
    payload: TicketReplyRequest,
    current_admin: User = Depends(get_current_admin),
    _csrf: None = Depends(verify_csrf),
):
    """Append an admin reply to a support ticket and mark it as answered."""
    ticket = await _get_ticket_or_404(ticket_id)

    if ticket.status == "closed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This ticket is closed",
        )

    now = datetime.utcnow()
    admin_name = current_admin.get_full_name().strip() or "پشتیبانی بیلیتیکو"
    ticket.messages.append(
        TicketMessage(
            sender_role="admin",
            sender_name=admin_name,
            sender_email=str(current_admin.email),
            body=payload.message.strip(),
            created_at=now,
        )
    )
    ticket.status = "answered"
    ticket.updated_at = now
    await ticket.save()
    return _serialize_ticket(ticket)


@router.patch(
    "/admin/tickets/{ticket_id}/status", response_model=SupportTicketResponse
)
async def admin_update_ticket_status(
    ticket_id: str,
    payload: TicketStatusUpdateRequest,
    current_admin: User = Depends(get_current_admin),
    _csrf: None = Depends(verify_csrf),
):
    """Allow an admin to close or reopen a support ticket."""
    ticket = await _get_ticket_or_404(ticket_id)
    now = datetime.utcnow()

    ticket.status = payload.status
    ticket.updated_at = now
    if payload.status == "closed":
        ticket.closed_at = now
        ticket.closed_by = current_admin.get_full_name().strip() or str(
            current_admin.email
        )
    else:
        ticket.closed_at = None
        ticket.closed_by = None

    await ticket.save()
    return _serialize_ticket(ticket)
