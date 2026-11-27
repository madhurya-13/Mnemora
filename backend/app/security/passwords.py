"""Password hashing using only the Python standard library.

PBKDF2-HMAC-SHA256 with a per-user random salt and a configurable iteration
count. This avoids adding a native dependency (bcrypt/argon2) while still
providing a reviewed, salted, deliberately slow hash. Stored format:

    pbkdf2_sha256$<iterations>$<salt_hex>$<hash_hex>

The iteration count is embedded so hashes can be upgraded over time without
invalidating existing passwords (see ``needs_rehash``).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from app.config import settings

ALGORITHM = "pbkdf2_sha256"
_SALT_BYTES = 16
_HASH_BYTES = 32


class PasswordPolicyError(ValueError):
    """Raised when a password does not satisfy the documented policy."""


def _iterations() -> int:
    return int(settings.password_hash_iterations)


def validate_password_policy(password: str) -> None:
    """Bounded length plus mixed character classes; never trims the value."""
    if not isinstance(password, str):
        raise PasswordPolicyError("Password must be text.")
    if len(password) < settings.password_min_length:
        raise PasswordPolicyError(
            f"Password must be at least {settings.password_min_length} characters."
        )
    if len(password) > 200:
        # Bound the work an unauthenticated caller can make the server do.
        raise PasswordPolicyError("Password must be at most 200 characters.")
    if not any(char.isalpha() for char in password):
        raise PasswordPolicyError("Password must contain at least one letter.")
    if not any(char.isdigit() for char in password):
        raise PasswordPolicyError("Password must contain at least one digit.")


def hash_password(password: str) -> str:
    validate_password_policy(password)
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _iterations(), dklen=_HASH_BYTES)
    return f"{ALGORITHM}${_iterations()}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    """Constant-time verification; any malformed record simply fails closed."""
    if not stored or not isinstance(password, str):
        return False
    try:
        algorithm, iterations_text, salt_hex, hash_hex = stored.split("$", 3)
        if algorithm != ALGORITHM:
            return False
        iterations = int(iterations_text)
        if iterations < 100_000 or iterations > 2_000_000:
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=len(expected))
    return hmac.compare_digest(candidate, expected)


def needs_rehash(stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algorithm, iterations_text, _, _ = stored.split("$", 3)
    except ValueError:
        return True
    return algorithm != ALGORITHM or int(iterations_text) < _iterations()
