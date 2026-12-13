"""User API endpoints."""

import asyncio
import json
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request as UrlRequest, urlopen

from core.config import settings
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
    UserCreate,
    UserLogin,
    UserResponse,
    UserUpdate,
)

router = APIRouter()


def _issue_session(response: Response, user: User) -> str:
    """Create a fresh access/refresh/csrf token set and attach it as cookies."""
    access_token = create_access_token(data={"sub": str(user.id)})
    refresh_token = create_refresh_token(data={"sub": str(user.id)})
    csrf_token = generate_csrf_token()
    set_auth_cookies(response, access_token, refresh_token, csrf_token)
    return csrf_token


@router.post(
    "/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED
)
async def register(user_data: UserCreate):
    """Register a new user."""
    # Check if user already exists
    existing_user = await User.find_one(User.email == user_data.email)
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered"
        )

    # Create new user
    user = User(
        email=user_data.email,
        phone=user_data.phone,
        first_name=user_data.first_name,
        last_name=user_data.last_name,
        hashed_password=User.get_password_hash(user_data.password),
    )
    await user.insert()

    return UserResponse(
        id=str(user.id),
        email=user.email,
        phone=user.phone,
        first_name=user.first_name,
        last_name=user.last_name,
        is_active=user.is_active,
        is_staff=user.is_staff,
        is_superuser=user.is_superuser,
        date_joined=user.date_joined,
        last_login=user.last_login,
    )


@router.post("/login", response_model=UserResponse)
async def login(credentials: UserLogin, response: Response):
    """Login user.

    Tokens are never returned in the response body — they're set as
    httpOnly cookies so client-side JavaScript can't read them (mitigates
    XSS-based token theft). The frontend just gets the user profile back.
    """
    user = await User.find_one(User.email == credentials.email)

    if not user or not user.verify_password(credentials.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user"
        )

    csrf_token = _issue_session(response, user)

    # Update last login
    user.last_login = datetime.utcnow()
    await user.save()

    return UserResponse(
        id=str(user.id),
        email=user.email,
        phone=user.phone,
        first_name=user.first_name,
        last_name=user.last_name,
        is_active=user.is_active,
        is_staff=user.is_staff,
        is_superuser=user.is_superuser,
        date_joined=user.date_joined,
        last_login=user.last_login,
        csrf_token=csrf_token,
    )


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

    return UserResponse(
        id=str(user.id),
        email=user.email,
        phone=user.phone,
        first_name=user.first_name,
        last_name=user.last_name,
        is_active=user.is_active,
        is_staff=user.is_staff,
        is_superuser=user.is_superuser,
        date_joined=user.date_joined,
        last_login=user.last_login,
        csrf_token=csrf_token,
    )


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

    return UserResponse(
        id=str(user.id),
        email=user.email,
        phone=user.phone,
        first_name=user.first_name,
        last_name=user.last_name,
        is_active=user.is_active,
        is_staff=user.is_staff,
        is_superuser=user.is_superuser,
        date_joined=user.date_joined,
        last_login=user.last_login,
        csrf_token=csrf_token,
    )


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
    return UserResponse(
        id=str(current_user.id),
        email=current_user.email,
        phone=current_user.phone,
        first_name=current_user.first_name,
        last_name=current_user.last_name,
        is_active=current_user.is_active,
        is_staff=current_user.is_staff,
        is_superuser=current_user.is_superuser,
        date_joined=current_user.date_joined,
        last_login=current_user.last_login,
        csrf_token=request.cookies.get(CSRF_COOKIE),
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

    return UserResponse(
        id=str(current_user.id),
        email=current_user.email,
        phone=current_user.phone,
        first_name=current_user.first_name,
        last_name=current_user.last_name,
        is_active=current_user.is_active,
        is_staff=current_user.is_staff,
        is_superuser=current_user.is_superuser,
        date_joined=current_user.date_joined,
        last_login=current_user.last_login,
    )


# Made with Bob
