"""Guest and future authenticated user identity."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.database.base import Base, UTCDateTime


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("guest_session_hash", name="uq_users_guest_session_hash"),
        CheckConstraint("role IN ('guest', 'user', 'admin')", name="ck_users_role"),
        Index("ix_users_email", "email"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    username: Mapped[str] = mapped_column(String(80), nullable=False, default="Guest")
    email: Mapped[str | None] = mapped_column(String(320), nullable=True, unique=True)
    guest_session_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Milestone 10 account layer (nullable: guests have no password).
    password_hash: Mapped[str | None] = mapped_column(String(200), nullable=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="guest")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=lambda: datetime.now(timezone.utc))

    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
