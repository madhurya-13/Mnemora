"""Account registration, login, logout and password change.

These endpoints extend the existing single opaque-session mechanism: a successful
login rotates the session token and the browser keeps using the same HttpOnly
cookie it already had. Guests are untouched.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.schemas.auth import (
    AccountResponse,
    ChangePasswordRequest,
    LoginRequest,
    RegisterRequest,
)
from app.security.metrics import metrics
from app.security.passwords import (
    PasswordPolicyError,
    hash_password,
    needs_rehash,
    validate_password_policy,
    verify_password,
)
from app.security.rate_limit import auth_rate_limit
from app.services.session_service import (
    _token_hash,
    clear_session_cookie,
    get_current_user,
    rotate_session,
)

router = APIRouter(
    prefix="/api/v1/auth",
    tags=["auth"],
    dependencies=[Depends(auth_rate_limit)],
)


def _account_payload(user: User) -> AccountResponse:
    return AccountResponse(
        user_id=user.user_id,
        username=user.username,
        email=user.email,
        role=user.role,  # type: ignore[arg-type]
        is_active=user.is_active,
        is_authenticated=bool(user.email and user.password_hash),
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )


@router.post("/register", response_model=AccountResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> AccountResponse:
    repo = UserRepository(db)
    if repo.get_by_email(str(payload.email)) is not None:
        # Do not reveal whether the address is registered beyond this generic conflict.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists.")
    try:
        password_hash = hash_password(payload.password)
    except PasswordPolicyError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    token = secrets.token_urlsafe(32)
    user = repo.create_account(
        email=str(payload.email),
        password_hash=password_hash,
        username=payload.display_name.strip(),
        session_hash=_token_hash(token),
    )
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)
    # Issue the new opaque token through the shared cookie helper.
    user.guest_session_hash = _token_hash(token)
    db.commit()
    from app.services.session_service import _set_session_cookie

    _set_session_cookie(response, token)
    metrics.increment("auth_events", event="register")
    return _account_payload(user)


@router.post("/login", response_model=AccountResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> AccountResponse:
    repo = UserRepository(db)
    user = repo.get_by_email(str(payload.email))
    # Always run a verification so timing does not reveal account existence.
    stored = user.password_hash if user is not None else None
    valid = verify_password(payload.password, stored)
    if user is None or not valid:
        metrics.increment("auth_events", event="login_failed")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account is disabled.")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
    rotate_session(db, user, response)
    request.state.user_id = str(user.user_id)
    db.refresh(user)
    metrics.increment("auth_events", event="login_success")
    return _account_payload(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    # Invalidate every cookie for this identity, then drop the client's cookie.
    user.guest_session_hash = _token_hash(secrets.token_urlsafe(32))
    db.commit()
    clear_session_cookie(response)
    metrics.increment("auth_events", event="logout")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=AccountResponse)
def me(user: User = Depends(get_current_user)) -> AccountResponse:
    return _account_payload(user)


@router.post("/password", response_model=AccountResponse)
def change_password(
    payload: ChangePasswordRequest,
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AccountResponse:
    if not user.password_hash or not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Current password is incorrect.")
    try:
        validate_password_policy(payload.new_password)
        user.password_hash = hash_password(payload.new_password)
    except PasswordPolicyError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    db.commit()
    # Rotate the session so other captured cookies stop working.
    rotate_session(db, user, response)
    db.refresh(user)
    metrics.increment("auth_events", event="password_changed")
    return _account_payload(user)
