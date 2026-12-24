"""
Authentication service (PHASE 2 - TASK 19).

Like the memory services, this layer never commits: it only flushes and
leaves the transaction to the caller. Failure cases that must persist
a side effect (revoking a token family on reuse) raise after mutating,
so the caller commits before returning the error.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth_settings import get_auth_settings
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.models import RefreshToken, User


class AuthenticationError(Exception):
    """Generic authentication failure. Carries no detail on purpose."""


class DuplicateEmailError(Exception):
    """An account with this (normalized) email already exists."""


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int


def normalize_email(email: str) -> str:
    return email.strip().lower()


def register_user(
    db: Session, *, email: str, password: str, display_name: str | None = None
) -> User:
    normalized = normalize_email(email)
    if db.execute(select(User.id).where(User.email == normalized)).first() is not None:
        raise DuplicateEmailError
    user = User(
        email=normalized,
        hashed_password=hash_password(password),
        display_name=display_name,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        raise DuplicateEmailError from None
    return user


def _issue_tokens(db: Session, user: User, family_id: uuid.UUID) -> TokenPair:
    settings = get_auth_settings()
    access_token, expires_in = create_access_token(user.id)
    raw_refresh = generate_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            family_id=family_id,
            token_hash=hash_refresh_token(raw_refresh),
            expires_at=datetime.now(timezone.utc)
            + timedelta(days=settings.refresh_token_ttl_days),
        )
    )
    db.flush()
    return TokenPair(access_token, raw_refresh, expires_in)


def _revoke_family(db: Session, family_id: uuid.UUID, now: datetime) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def login(db: Session, *, email: str, password: str) -> TokenPair:
    user = db.execute(
        select(User).where(User.email == normalize_email(email))
    ).scalar_one_or_none()
    password_ok = verify_password(password, user.hashed_password if user else None)
    if user is None or not password_ok or not user.is_active:
        raise AuthenticationError
    return _issue_tokens(db, user, uuid.uuid4())


def refresh(db: Session, *, refresh_token: str) -> TokenPair:
    now = datetime.now(timezone.utc)
    row = db.execute(
        select(RefreshToken)
        .where(RefreshToken.token_hash == hash_refresh_token(refresh_token))
        .with_for_update()
    ).scalar_one_or_none()

    if row is None:
        raise AuthenticationError

    if row.revoked_at is not None:
        # A revoked token was presented again: treat the family as stolen.
        _revoke_family(db, row.family_id, now)
        raise AuthenticationError

    if row.expires_at <= now:
        row.revoked_at = now
        db.flush()
        raise AuthenticationError

    user = db.get(User, row.user_id)
    if user is None or not user.is_active:
        _revoke_family(db, row.family_id, now)
        raise AuthenticationError

    row.revoked_at = now
    return _issue_tokens(db, user, row.family_id)


def logout(db: Session, *, refresh_token: str) -> None:
    """Revokes the whole session (token family). Unknown tokens are ignored."""
    row = db.execute(
        select(RefreshToken).where(
            RefreshToken.token_hash == hash_refresh_token(refresh_token)
        )
    ).scalar_one_or_none()
    if row is not None:
        _revoke_family(db, row.family_id, datetime.now(timezone.utc))