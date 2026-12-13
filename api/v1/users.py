"""User API endpoints."""

import asyncio
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request as UrlRequest, urlopen

from core.config import settings
from core.email import send_otp_email
from core.security import (
    CSRF_COOKIE,
    REFRESH_TOKEN_COOKIE,
    clear_auth_cookies,
    create_access_token,
    create_refresh_token,
    generate_csrf_token,
    get_current_active_user,
    get_current_user,
    set_auth_cookies,
    verify_csrf,
    verify_token,
)
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from models.user import User
from schemas.user import (
    GoogleAuthRequest,
    OtpSentResponse,
    ResendOtpRequest,
    UserCreate,
    UserLogin,
    UserResponse,
    UserUpdate,
    VerifyOtpRequest,
)

router = APIRouter()


def _issue_session(response: Response, user: User) -> str:
    """Create a fresh access/refresh/csrf token set and attach it as cookies."""
    access_token = create_access_token(data={"sub": str(user.id)})
    refresh_token = create_refresh_token(data={"sub": str(user.id)})
    csrf_token = generate_csrf_token()
    set_auth_cookies(response, access_token, refresh_token, csrf_token)
    return csrf_token


_PERSIAN_ARABIC_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _normalize_otp_code(code: str) -> str:
    """Trim whitespace and normalize Persian/Arabic digits to ASCII."""
    return code.strip().translate(_PERSIAN_ARABIC_DIGITS)


def _generate_otp_code() -> str:
    """Generate a cryptographically secure 6-digit numeric OTP."""
    return f"{secrets.randbelow(1_000_000):06d}"


def _hash_otp_code(email: str, code: str) -> str:
    """Compute an HMAC-SHA256 digest of the OTP bound to the user's email."""
    message = f"{email.strip().lower()}:{code}".encode("utf-8")
    return hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        message,
        hashlib.sha256,
    ).hexdigest()


def _build_user_response(user: User, csrf_token: Optional[str] = None) -> UserResponse:
    """Build a consistent UserResponse including the numeric role (0/1/2)."""
    effective_role = user.get_effective_role()
    return UserResponse(
        id=str(user.id),
        email=user.email,
        phone=user.phone,
        first_name=user.first_name,
        last_name=user.last_name,
        role=effective_role,
        is_active=user.is_active,
        is_email_verified=user.is_email_verified,
        is_staff=effective_role in (0, 1),
        is_superuser=effective_role == 0,
        date_joined=user.date_joined,
        last_login=user.last_login,
        csrf_token=csrf_token,
    )


@router.post(
    "/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED
)
async def register(user_data: UserCreate):
    """Register a new user and send a 6-digit OTP verification email via Resend."""
    normalized_email = user_data.email.strip().lower()
    existing_user = await User.find_one(User.email == normalized_email)

    if existing_user and existing_user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered"
        )

    otp_code = _generate_otp_code()
    now = datetime.utcnow()
    otp_expires_at = now + timedelta(minutes=settings.OTP_EXPIRE_MINUTES)
    otp_hash = _hash_otp_code(normalized_email, otp_code)

    # Dispatch the email before persisting so a Resend error never leaves an orphan record
    await send_otp_email(normalized_email, user_data.first_name, otp_code)

    if existing_user:
        existing_user.phone = user_data.phone
        existing_user.first_name = user_data.first_name
        existing_user.last_name = user_data.last_name
        existing_user.hashed_password = User.get_password_hash(user_data.password)
        existing_user.is_email_verified = False
        existing_user.email_otp_hash = otp_hash
        existing_user.email_otp_expires_at = otp_expires_at
        existing_user.email_otp_sent_at = now
        existing_user.email_otp_attempts = 0
        await existing_user.save()
        user = existing_user
    else:
        user = User(
            email=normalized_email,
            phone=user_data.phone,
            first_name=user_data.first_name,
            last_name=user_data.last_name,
            hashed_password=User.get_password_hash(user_data.password),
            is_email_verified=False,
            email_otp_hash=otp_hash,
            email_otp_expires_at=otp_expires_at,
            email_otp_sent_at=now,
            email_otp_attempts=0,
        )
        await user.insert()

    return _build_user_response(user)


@router.post("/verify-otp", response_model=UserResponse)
async def verify_otp(payload: VerifyOtpRequest, response: Response):
    """Verify a user's email with the 6-digit OTP and sign them in."""
    normalized_email = payload.email.strip().lower()
    code = _normalize_otp_code(payload.code)

    if len(code) != 6 or not code.isdigit():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid verification code",
        )

    user = await User.find_one(User.email == normalized_email)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid verification code",
        )

    if user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email is already verified",
        )

    if user.email_otp_attempts >= settings.OTP_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many invalid attempts. Please request a new code.",
        )

    now = datetime.utcnow()
    if (
        not user.email_otp_hash
        or not user.email_otp_expires_at
        or now > user.email_otp_expires_at
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification code has expired. Please request a new code.",
        )

    expected_hash = _hash_otp_code(normalized_email, code)
    if not secrets.compare_digest(user.email_otp_hash, expected_hash):
        user.email_otp_attempts += 1
        await user.save()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid verification code",
        )

    user.is_email_verified = True
    user.email_otp_hash = None
    user.email_otp_expires_at = None
    user.email_otp_sent_at = None
    user.email_otp_attempts = 0
    user.last_login = now
    await user.save()

    csrf_token = _issue_session(response, user)
    return _build_user_response(user, csrf_token=csrf_token)


@router.post("/resend-otp", response_model=OtpSentResponse)
async def resend_otp(payload: ResendOtpRequest):
    """Send a fresh 6-digit OTP email for an unverified account."""
    normalized_email = payload.email.strip().lower()
    user = await User.find_one(User.email == normalized_email)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    if user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email is already verified",
        )

    now = datetime.utcnow()
    if user.email_otp_sent_at:
        elapsed = (now - user.email_otp_sent_at).total_seconds()
        if elapsed < settings.OTP_RESEND_COOLDOWN_SECONDS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Please wait before requesting a new code",
            )

    otp_code = _generate_otp_code()
    await send_otp_email(normalized_email, user.first_name, otp_code)

    user.email_otp_hash = _hash_otp_code(normalized_email, otp_code)
    user.email_otp_expires_at = now + timedelta(minutes=settings.OTP_EXPIRE_MINUTES)
    user.email_otp_sent_at = now
    user.email_otp_attempts = 0
    await user.save()

    return OtpSentResponse(
        detail="Verification code sent",
        cooldown_seconds=settings.OTP_RESEND_COOLDOWN_SECONDS,
    )


@router.post("/login", response_model=UserResponse)
async def login(credentials: UserLogin, response: Response):
    """Login user.

    Tokens are never returned in the response body — they're set as
    httpOnly cookies so client-side JavaScript can't read them (mitigates
    XSS-based token theft). The frontend just gets the user profile back.
    """
    user = await User.find_one(User.email == credentials.email.strip().lower())
    if not user and credentials.email != credentials.email.strip().lower():
        user = await User.find_one(User.email == credentials.email)

    if not user or not user.verify_password(credentials.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Email not verified"
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user"
        )

    csrf_token = _issue_session(response, user)

    # Update last login
    user.last_login = datetime.utcnow()
    await user.save()

    return _build_user_response(user, csrf_token=csrf_token)


def _exchange_google_code(code: str, redirect_uri: str) -> dict:
    """Exchange a Google OAuth authorization code for verified user info."""
    token_body = urlencode(
        {
            "code": code,
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")

    token_req = UrlRequest(
        "https://oauth2.googleapis.com/token",
        data=token_body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(token_req, timeout=15) as resp:
            token_data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="ignore")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Google token exchange failed: {err_body or exc.reason}",
        )
    except URLError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to reach Google authentication servers",
        )

    google_access_token = token_data.get("access_token")
    if not google_access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google did not return an access token",
        )

    userinfo_req = UrlRequest(
        "https://www.googleapis.com/oauth2/v3/userinfo",
        headers={"Authorization": f"Bearer {google_access_token}"},
        method="GET",
    )
    try:
        with urlopen(userinfo_req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (HTTPError, URLError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Failed to fetch Google user profile",
        )


@router.post("/google", response_model=UserResponse)
async def google_login(payload: GoogleAuthRequest, response: Response):
    """Continue with Google: exchange OAuth code, find/create user, issue cookies."""
    if not settings.GOOGLE_CLIENT_ID or not settings.GOOGLE_CLIENT_SECRET:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured on the server",
        )

    google_user = await asyncio.to_thread(
        _exchange_google_code, payload.code, payload.redirect_uri
    )

    email = (google_user.get("email") or "").strip().lower()
    if not email or not google_user.get("email_verified", False):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google account email is missing or unverified",
        )

    google_sub = google_user.get("sub")
    user = await User.find_one(User.email == email)

    if user:
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user"
            )
        if google_sub and not user.google_id:
            user.google_id = google_sub
        if not user.is_email_verified:
            user.is_email_verified = True
            user.email_otp_hash = None
            user.email_otp_expires_at = None
            user.email_otp_sent_at = None
            user.email_otp_attempts = 0
        user.last_login = datetime.utcnow()
        await user.save()
    else:
        given_name = (google_user.get("given_name") or "").strip()
        family_name = (google_user.get("family_name") or "").strip()
        if not given_name:
            given_name = (google_user.get("name") or email.split("@")[0]).strip()

        user = User(
            email=email,
            first_name=given_name,
            last_name=family_name,
            hashed_password="",
            google_id=google_sub,
            auth_provider="google",
            last_login=datetime.utcnow(),
        )
        await user.insert()

    csrf_token = _issue_session(response, user)

    return _build_user_response(user, csrf_token=csrf_token)


@router.post("/refresh", response_model=UserResponse)
async def refresh_session(
    request: Request, response: Response, _csrf: None = Depends(verify_csrf)
):
    """Issue a new access/refresh token pair from a valid refresh-token cookie."""
    refresh_token = request.cookies.get(REFRESH_TOKEN_COOKIE)
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing refresh token",
        )

    payload = verify_token(refresh_token, expected_type="refresh")
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
        )

    user = await User.get(user_id)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found"
        )

    # Rotate both tokens (and the CSRF token) on every refresh.
    csrf_token = _issue_session(response, user)

    return _build_user_response(user, csrf_token=csrf_token)


@router.post("/logout")
async def logout(response: Response, _csrf: None = Depends(verify_csrf)):
    """Clear all auth cookies."""
    clear_auth_cookies(response)
    return {"detail": "Logged out"}


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(
    request: Request, current_user: User = Depends(get_current_active_user)
):
    """Get current user information."""
    return _build_user_response(
        current_user, csrf_token=request.cookies.get(CSRF_COOKIE)
    )


@router.put("/me", response_model=UserResponse)
async def update_current_user(
    user_update: UserUpdate,
    current_user: User = Depends(get_current_active_user),
    _csrf: None = Depends(verify_csrf),
):
    """Update current user information."""
    if user_update.phone is not None:
        current_user.phone = user_update.phone
    if user_update.first_name is not None:
        current_user.first_name = user_update.first_name
    if user_update.last_name is not None:
        current_user.last_name = user_update.last_name

    await current_user.save()

    return _build_user_response(current_user)


# Made with Bob
