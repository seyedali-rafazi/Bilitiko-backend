"""Role-based Admin Panel API endpoints.

Protected by JWT httpOnly cookies (or Bearer token) + role checks:
  - Role 0 (Super Admin): full access, including promoting/demoting users <-> admins
  - Role 1 (Admin): monitoring access to dashboard, users, bookings, and toggling regular user status
  - Role 2 (User): no access (403 Forbidden)

All state-changing endpoints also enforce double-submit CSRF validation.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from beanie import PydanticObjectId
from core.security import (
    get_current_admin,
    get_current_superuser,
    verify_csrf,
)
from fastapi import APIRouter, Depends, HTTPException, Query, status
from models.booking import Booking, BookingStatus, BookingType
from models.user import User, UserRole
from schemas.user import AdminUserRoleUpdate, AdminUserStatusUpdate

router = APIRouter()


def _serialize_user(
    user: User,
    bookings_count: int = 0,
    total_spent: float = 0.0,
) -> Dict[str, Any]:
    effective_role = user.get_effective_role()
    return {
        "id": str(user.id),
        "email": user.email,
        "phone": user.phone,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "role": effective_role,
        "is_active": user.is_active,
        "auth_provider": user.auth_provider,
        "date_joined": user.date_joined.isoformat() if user.date_joined else None,
        "last_login": user.last_login.isoformat() if user.last_login else None,
        "bookings_count": bookings_count,
        "total_spent": total_spent,
    }


def _serialize_booking(
    booking: Booking,
    user_map: Optional[Dict[str, User]] = None,
) -> Dict[str, Any]:
    user = user_map.get(booking.user_id) if (user_map and booking.user_id) else None
    return {
        "id": str(booking.id),
        "user_id": booking.user_id,
        "user_name": user.get_full_name() if user else None,
        "user_email": user.email if user else booking.contact_email,
        "booking_type": booking.booking_type.value
        if isinstance(booking.booking_type, BookingType)
        else str(booking.booking_type),
        "tracking_code": booking.tracking_code,
        "contact_email": booking.contact_email,
        "contact_phone": booking.contact_phone,
        "passengers_count": len(booking.passengers or []),
        "total_price": booking.total_price,
        "status": booking.status.value
        if isinstance(booking.status, BookingStatus)
        else str(booking.status),
        "seat_numbers": booking.seat_numbers or [],
        "created_at": booking.created_at.isoformat() if booking.created_at else None,
    }


@router.get("/stats", status_code=status.HTTP_200_OK)
async def get_admin_stats(
    _admin: User = Depends(get_current_admin),
):
    """Overview KPIs for the Admin Panel dashboard."""
    users = await User.find_all().sort("-date_joined").to_list()
    bookings = await Booking.find_all().sort("-created_at").to_list()

    total_users = len(users)
    active_users = sum(1 for u in users if u.is_active)
    inactive_users = total_users - active_users

    super_admins_count = sum(
        1 for u in users if u.get_effective_role() == UserRole.SUPER_ADMIN
    )
    admins_count = sum(1 for u in users if u.get_effective_role() == UserRole.ADMIN)
    regular_users_count = sum(
        1 for u in users if u.get_effective_role() == UserRole.USER
    )

    now = datetime.utcnow()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    total_bookings = len(bookings)
    confirmed_bookings = sum(
        1 for b in bookings if b.status == BookingStatus.CONFIRMED
    )
    pending_bookings = sum(1 for b in bookings if b.status == BookingStatus.PENDING)
    cancelled_bookings = sum(
        1 for b in bookings if b.status == BookingStatus.CANCELLED
    )

    revenue_bookings = [b for b in bookings if b.status != BookingStatus.CANCELLED]
    total_revenue = sum(float(b.total_price or 0) for b in revenue_bookings)
    today_revenue = sum(
        float(b.total_price or 0)
        for b in revenue_bookings
        if b.created_at and b.created_at >= today_start
    )
    month_revenue = sum(
        float(b.total_price or 0)
        for b in revenue_bookings
        if b.created_at and b.created_at >= month_start
    )

    bookings_by_type = {
        "flight": sum(1 for b in bookings if b.booking_type == BookingType.FLIGHT),
        "bus": sum(1 for b in bookings if b.booking_type == BookingType.BUS),
        "train": sum(1 for b in bookings if b.booking_type == BookingType.TRAIN),
    }

    booking_counts_by_user: Dict[str, int] = {}
    spent_by_user: Dict[str, float] = {}
    for b in bookings:
        if b.user_id:
            booking_counts_by_user[b.user_id] = (
                booking_counts_by_user.get(b.user_id, 0) + 1
            )
            if b.status != BookingStatus.CANCELLED:
                spent_by_user[b.user_id] = spent_by_user.get(b.user_id, 0.0) + float(
                    b.total_price or 0
                )

    user_map = {str(u.id): u for u in users}

    recent_users = [
        _serialize_user(
            u,
            bookings_count=booking_counts_by_user.get(str(u.id), 0),
            total_spent=spent_by_user.get(str(u.id), 0.0),
        )
        for u in users[:6]
    ]
    recent_bookings = [_serialize_booking(b, user_map) for b in bookings[:6]]

    return {
        "total_users": total_users,
        "active_users": active_users,
        "inactive_users": inactive_users,
        "super_admins_count": super_admins_count,
        "admins_count": admins_count,
        "regular_users_count": regular_users_count,
        "total_bookings": total_bookings,
        "confirmed_bookings": confirmed_bookings,
        "pending_bookings": pending_bookings,
        "cancelled_bookings": cancelled_bookings,
        "total_revenue": total_revenue,
        "today_revenue": today_revenue,
        "month_revenue": month_revenue,
        "bookings_by_type": bookings_by_type,
        "recent_users": recent_users,
        "recent_bookings": recent_bookings,
    }


@router.get("/users", status_code=status.HTTP_200_OK)
async def list_users_for_admin(
    search: Optional[str] = Query(None, max_length=100),
    role: Optional[int] = Query(None, ge=0, le=2),
    is_active: Optional[bool] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    _admin: User = Depends(get_current_admin),
):
    """List and filter users for the admin monitoring panel."""
    all_users = await User.find_all().sort("-date_joined").to_list()

    filtered: List[User] = []
    search_term = (search or "").strip().lower()
    for u in all_users:
        effective_role = u.get_effective_role()
        if role is not None and effective_role != role:
            continue
        if is_active is not None and u.is_active != is_active:
            continue
        if search_term:
            haystack = " ".join(
                [
                    u.first_name or "",
                    u.last_name or "",
                    u.email or "",
                    u.phone or "",
                ]
            ).lower()
            if search_term not in haystack:
                continue
        filtered.append(u)

    total = len(filtered)
    page = filtered[skip : skip + limit]

    page_ids = [str(u.id) for u in page]
    bookings_by_user: Dict[str, int] = {}
    spent_by_user: Dict[str, float] = {}
    if page_ids:
        user_bookings = await Booking.find({"user_id": {"$in": page_ids}}).to_list()
        for b in user_bookings:
            if b.user_id:
                bookings_by_user[b.user_id] = bookings_by_user.get(b.user_id, 0) + 1
                if b.status != BookingStatus.CANCELLED:
                    spent_by_user[b.user_id] = spent_by_user.get(
                        b.user_id, 0.0
                    ) + float(b.total_price or 0)

    results = [
        _serialize_user(
            u,
            bookings_count=bookings_by_user.get(str(u.id), 0),
            total_spent=spent_by_user.get(str(u.id), 0.0),
        )
        for u in page
    ]
    return {"total": total, "skip": skip, "limit": limit, "results": results}


@router.get("/users/{user_id}", status_code=status.HTTP_200_OK)
async def get_user_detail_for_admin(
    user_id: str,
    _admin: User = Depends(get_current_admin),
):
    """Get a single user's profile and recent bookings."""
    try:
        user = await User.get(PydanticObjectId(user_id))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid user ID"
        )
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )

    user_bookings = (
        await Booking.find(Booking.user_id == str(user.id))
        .sort("-created_at")
        .limit(20)
        .to_list()
    )
    total_spent = sum(
        float(b.total_price or 0)
        for b in user_bookings
        if b.status != BookingStatus.CANCELLED
    )
    user_map = {str(user.id): user}

    return {
        "user": _serialize_user(
            user, bookings_count=len(user_bookings), total_spent=total_spent
        ),
        "bookings": [_serialize_booking(b, user_map) for b in user_bookings],
    }


@router.patch("/users/{user_id}/role", status_code=status.HTTP_200_OK)
async def update_user_role(
    user_id: str,
    body: AdminUserRoleUpdate,
    current_superadmin: User = Depends(get_current_superuser),
    _csrf: None = Depends(verify_csrf),
):
    """Super Admin only: promote a user (2) to Admin (1) or demote Admin (1) to User (2)."""
    try:
        target_user = await User.get(PydanticObjectId(user_id))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid user ID"
        )
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )

    if str(target_user.id) == str(current_superadmin.id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot change your own role",
        )

    if target_user.get_effective_role() == UserRole.SUPER_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot modify another Super Admin's role",
        )

    target_user.set_role(body.role)
    await target_user.save()

    return {
        "success": True,
        "user": _serialize_user(target_user),
    }


@router.patch("/users/{user_id}/status", status_code=status.HTTP_200_OK)
async def update_user_status(
    user_id: str,
    body: AdminUserStatusUpdate,
    current_admin: User = Depends(get_current_admin),
    _csrf: None = Depends(verify_csrf),
):
    """Activate or deactivate a user account.

    - Nobody can deactivate themselves or a Super Admin (0).
    - Regular Admins (1) can only toggle status for Regular Users (2).
    - Super Admins (0) can toggle status for both Admins (1) and Users (2).
    """
    try:
        target_user = await User.get(PydanticObjectId(user_id))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid user ID"
        )
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )

    if str(target_user.id) == str(current_admin.id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot change your own status",
        )

    target_role = target_user.get_effective_role()
    actor_role = current_admin.get_effective_role()

    if target_role == UserRole.SUPER_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot change status of a Super Admin",
        )

    if target_role == UserRole.ADMIN and actor_role != UserRole.SUPER_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a Super Admin can change an Admin's status",
        )

    target_user.is_active = body.is_active
    await target_user.save()

    return {
        "success": True,
        "user": _serialize_user(target_user),
    }


@router.get("/bookings", status_code=status.HTTP_200_OK)
async def list_bookings_for_admin(
    search: Optional[str] = Query(None, max_length=100),
    booking_status: Optional[str] = Query(None, alias="status"),
    booking_type: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    _admin: User = Depends(get_current_admin),
):
    """List and filter bookings for admin monitoring."""
    query_filters: Dict[str, Any] = {}
    if booking_status:
        query_filters["status"] = booking_status
    if booking_type:
        query_filters["booking_type"] = booking_type
    if search and search.strip():
        escaped = re.escape(search.strip())
        regex = {"$regex": escaped, "$options": "i"}
        query_filters["$or"] = [
            {"tracking_code": regex},
            {"contact_email": regex},
            {"contact_phone": regex},
        ]

    cursor = Booking.find(query_filters).sort("-created_at")
    total = await cursor.count()
    items = await cursor.skip(skip).limit(limit).to_list()

    user_ids = list({b.user_id for b in items if b.user_id})
    user_map: Dict[str, User] = {}
    if user_ids:
        obj_ids = []
        for uid in user_ids:
            try:
                obj_ids.append(PydanticObjectId(uid))
            except Exception:
                pass
        if obj_ids:
            matched_users = await User.find({"_id": {"$in": obj_ids}}).to_list()
            user_map = {str(u.id): u for u in matched_users}

    return {
        "total": total,
        "skip": skip,
        "limit": limit,
        "results": [_serialize_booking(b, user_map) for b in items],
    }
