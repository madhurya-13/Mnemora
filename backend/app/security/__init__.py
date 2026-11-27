"""Security primitives introduced in Milestone 10.

Nothing in this package replaces the existing guest-session model. The account
layer reuses the same opaque HttpOnly cookie so there is exactly one session
mechanism in MNEMORA.
"""

from app.security.passwords import hash_password, needs_rehash, verify_password

__all__ = ["hash_password", "verify_password", "needs_rehash"]
