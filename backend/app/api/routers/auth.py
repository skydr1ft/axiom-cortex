"""Authentication endpoints (PHASE 2 - TASK 19)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id
from app.core.database import get_db
from app.models import User
from app.schemas.auth import (
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserProfile,
)
from app.services import auth_service
from app.services.auth_service import AuthenticationError, DuplicateEmailError

router = APIRouter(prefix="/auth", tags=["auth"])

_UNAUTHORIZED = {"WWW-Authenticate": "Bearer"}


def _token_response(pair: auth_service.TokenPair, response: Response) -> TokenResponse:
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        expires_in=pair.expires_in,
    )


@router.post(
    "/register",
    response_model=UserProfile,
    status_code=201,
    responses={409: {"description": "Email already registered"}},
)
def register(body: RegisterRequest, db: Session = Depends(get_db)) -> UserProfile:
    try:
        user = auth_service.register_user(
            db,
            email=body.email,
            password=body.password,
            display_name=body.display_name,
        )
        db.commit()
    except DuplicateEmailError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email already registered")
    return UserProfile.model_validate(user)


@router.post(
    "/login",
    response_model=TokenResponse,
    responses={401: {"description": "Invalid email or password"}},
)
def login(
    body: LoginRequest, response: Response, db: Session = Depends(get_db)
) -> TokenResponse:
    try:
        pair = auth_service.login(db, email=body.email, password=body.password)
        db.commit()
    except AuthenticationError:
        db.rollback()
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password",
            headers=_UNAUTHORIZED,
        )
    return _token_response(pair, response)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    responses={401: {"description": "Invalid or expired refresh token"}},
)
def refresh(
    body: RefreshRequest, response: Response, db: Session = Depends(get_db)
) -> TokenResponse:
    try:
        pair = auth_service.refresh(db, refresh_token=body.refresh_token)
        db.commit()
    except AuthenticationError:
        db.commit()  # persists a family revocation after token reuse
        raise HTTPException(
            status_code=401,
            detail="Invalid refresh token",
            headers=_UNAUTHORIZED,
        )
    return _token_response(pair, response)


@router.post("/logout", status_code=204)
def logout(body: RefreshRequest, db: Session = Depends(get_db)) -> Response:
    """Revokes the session of the supplied refresh token. Always 204."""
    auth_service.logout(db, refresh_token=body.refresh_token)
    db.commit()
    return Response(status_code=204)


@router.get(
    "/me",
    response_model=UserProfile,
    responses={401: {"description": "Not authenticated"}},
)
def me(
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> UserProfile:
    return UserProfile.model_validate(db.get(User, user_id))