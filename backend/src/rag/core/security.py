"""Password hashing and access-token issuing.

Kept free of FastAPI imports so the primitives can be unit tested directly.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt
from pwdlib import PasswordHash

from rag.core.config import settings

# recommended() is Argon2id in pwdlib's current default; the cost parameters are
# pwdlib's, so they track upstream security fixes without local tuning.
_password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    # pwdlib raises on malformed/legacy hashes; treat those as a failed login
    # rather than a 500.
    try:
        return _password_hash.verify(password, password_hash)
    except Exception:
        return False


def create_access_token(*, user_id: UUID, org_id: UUID) -> str:
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "org": str(org_id),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.jwt_ttl_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any] | None:
    """Return the claims, or None if the token is invalid, expired or tampered."""
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        return None
