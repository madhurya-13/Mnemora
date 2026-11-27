"""Account schemas for the optional email/password layer.

Guests keep working exactly as before; an account simply lets the same opaque
session be recovered from another browser. Email addresses are validated with a
bounded pattern so no extra dependency is required.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.config import settings

_EMAIL_PATTERN = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}"
    r"@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)

EmailAddress = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=320)]


def validate_email(value: str) -> str:
    if not _EMAIL_PATTERN.match(value):
        raise ValueError("Enter a valid email address.")
    local, _, domain = value.rpartition("@")
    if len(local) > 64 or len(domain) > 255:
        raise ValueError("Enter a valid email address.")
    return value


class RegisterRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailAddress
    password: str = Field(min_length=settings.password_min_length, max_length=200)
    display_name: str = Field(default="", max_length=80)

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return validate_email(value)

    @field_validator("password")
    @classmethod
    def _password_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Password cannot be blank.")
        return value


class LoginRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    email: EmailAddress
    password: str = Field(min_length=1, max_length=200)

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return validate_email(value)


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    username: str
    email: str | None
    role: Literal["guest", "user", "admin"]
    is_active: bool
    is_authenticated: bool
    created_at: datetime
    last_login_at: datetime | None


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=settings.password_min_length, max_length=200)
