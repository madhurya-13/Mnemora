"""User identity lookups used by the session dependency and account layer."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.user import User


class UserRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_guest_session_hash(self, session_hash: str) -> User | None:
        return self.db.scalar(select(User).where(User.guest_session_hash == session_hash))

    def get_by_email(self, email: str) -> User | None:
        return self.db.scalar(select(User).where(func.lower(User.email) == email.lower()))

    def get_by_id(self, user_id) -> User | None:
        return self.db.get(User, user_id)

    def create_guest(self, session_hash: str) -> User:
        user = User(guest_session_hash=session_hash, role="guest")
        self.db.add(user)
        self.db.flush()
        return user

    def create_account(self, *, email: str, password_hash: str, username: str, session_hash: str) -> User:
        user = User(
            guest_session_hash=session_hash,
            email=email.lower(),
            password_hash=password_hash,
            username=username or email.split("@")[0][:80],
            role="user",
            is_active=True,
        )
        self.db.add(user)
        self.db.flush()
        return user
