"""
Current-user dependency (PHASE 2 - TASK 19).

Replaces the development-only X-User-Id header. Requests must carry
"Authorization: Bearer <access token>" issued by POST /auth/login.
The token is verified (signature, expiry, issuer, type) and the user
it references must still exist and be active. Any failure returns the
same generic 401. There is no insecure fallback.
"""

from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import InvalidAccessToken, decode_access_token
from app.models import User

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="JWT access token returned by POST /auth/login.",
)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> uuid.UUID:
    if credentials is None:
        raise _unauthorized()
    try:
        user_id = decode_access_token(credentials.credentials)
    except InvalidAccessToken:
        raise _unauthorized() from None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise _unauthorized()
    return user.id