"""
Password hashing (Argon2id) and token primitives (PHASE 2 - TASK 19).

- Passwords: Argon2id via pwdlib. Never logged or returned.
- Access tokens: short-lived JWT, algorithm fixed to HS256 (never read
  from the token header), issuer and type checked.
- Refresh tokens: opaque random strings; only their SHA-256 hash is
  stored (the value has 384 bits of entropy, so a fast hash is enough).
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash

from app.core.auth_settings import get_auth_settings

JWT_ALGORITHM = "HS256"
JWT_ISSUER = "axiom-cortex"
ACCESS_TOKEN_TYPE = "access"

_password_hash = PasswordHash.recommended()  # Argon2id
# Used to spend the same time on unknown users as on known ones.
_DUMMY_HASH = _password_hash.hash(secrets.token_urlsafe(16))


class InvalidAccessToken(Exception):
    """Raised for any invalid, expired or malformed access token."""


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        _password_hash.verify(password, _DUMMY_HASH)
        return False
    try:
        return bool(_password_hash.verify(password, password_hash))
    except Exception:
        return False


def create_access_token(user_id: uuid.UUID) -> tuple[str, int]:
    """Returns (token, expires_in_seconds)."""
    settings = get_auth_settings()
    now = datetime.now(timezone.utc)
    expires_in = settings.access_token_ttl_minutes * 60
    payload = {
        "sub": str(user_id),
        "iss": JWT_ISSUER,
        "type": ACCESS_TOKEN_TYPE,
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(payload, settings.secret_key, algorithm=JWT_ALGORITHM)
    return token, expires_in


def decode_access_token(token: str) -> uuid.UUID:
    settings = get_auth_settings()
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[JWT_ALGORITHM],
            issuer=JWT_ISSUER,
            options={"require": ["exp", "iat", "sub", "iss"]},
        )
        if payload.get("type") != ACCESS_TOKEN_TYPE:
            raise InvalidAccessToken
        return uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, ValueError, KeyError, TypeError):
        raise InvalidAccessToken from None


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()