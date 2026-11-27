"""Opaque, HttpOnly sessions with only hashes persisted in SQLite.

Milestone 10 keeps this single session mechanism. Accounts authenticate with a
password once, then continue to use the same opaque cookie; the cookie value is
rotated on login and logout so a captured value cannot be replayed after a
credential change.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database.db import get_db
from app.models.user import User
from app.repositories.user_repository import UserRepository


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.guest_session_cookie,
        value=token,
        max_age=settings.guest_session_max_age_seconds,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_same_site,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.guest_session_cookie,
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_same_site,
    )


def rotate_session(db: Session, user: User, response: Response) -> None:
    """Issue a fresh opaque token for this user (prevents session fixation)."""
    token = secrets.token_urlsafe(32)
    user.guest_session_hash = _token_hash(token)
    if user.email:
        user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    _set_session_cookie(response, token)


def get_current_user(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> User:
    """Resolve the opaque session cookie; the client never chooses an owner ID."""
    token = request.cookies.get(settings.guest_session_cookie)
    repo = UserRepository(db)
    user = repo.get_by_guest_session_hash(_token_hash(token)) if token else None
    if user is not None:
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This account is disabled.",
            )
        request.state.user_id = str(user.user_id)
        return user

    token = secrets.token_urlsafe(32)
    user = repo.create_guest(_token_hash(token))
    db.commit()
    _set_session_cookie(response, token)
    request.state.user_id = str(user.user_id)
    return user


def require_account(user: User = Depends(get_current_user)) -> User:
    """Dependency for endpoints that require an email/password account."""
    if not user.email or not user.password_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in with an account to use this feature.",
        )
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator access required.")
    return user
