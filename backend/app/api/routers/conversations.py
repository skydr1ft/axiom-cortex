"""Conversation and message endpoints (TASK 23). User comes from the token."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id
from app.core.database import get_db
from app.schemas.conversation_api import (
    ConversationCreate,
    ConversationList,
    ConversationOut,
    MessageBatch,
    MessageBatchResult,
    MessageList,
    MessageOut,
)
from app.services import conversation_service as service

router = APIRouter(prefix="/conversations", tags=["conversations"])

_NOT_FOUND = {404: {"description": "Conversation not found"}}


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Conversation not found")


@router.post("", response_model=ConversationOut, status_code=201,
             responses={200: {"description": "Already stored"}})
def create_conversation(
    body: ConversationCreate,
    response: Response,
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    try:
        conversation, created = service.create_conversation(db, user_id, **body.model_dump())
        db.commit()
    except IntegrityError:  # two identical imports at the same moment
        db.rollback()
        raise HTTPException(status_code=409, detail="Already being imported; retry")
    if not created:
        response.status_code = 200
    return ConversationOut.model_validate(conversation)


@router.get("", response_model=ConversationList)
def list_conversations(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    items = service.list_conversations(db, user_id, limit=limit, offset=offset)
    return ConversationList(
        items=[ConversationOut.model_validate(c) for c in items], limit=limit, offset=offset
    )


@router.get("/{conversation_id}", response_model=ConversationOut, responses=_NOT_FOUND)
def get_conversation(
    conversation_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    try:
        conversation = service.get_conversation(db, user_id, conversation_id)
    except service.ConversationNotFound:
        raise _not_found()
    return ConversationOut.model_validate(conversation)


@router.post("/{conversation_id}/messages", response_model=MessageBatchResult,
             status_code=201, responses=_NOT_FOUND)
def add_messages(
    conversation_id: uuid.UUID,
    body: MessageBatch,
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    try:
        added, skipped = service.add_messages(
            db, user_id, conversation_id, [m.model_dump() for m in body.messages]
        )
        db.commit()
    except service.ConversationNotFound:
        db.rollback()
        raise _not_found()
    except Exception:
        db.rollback()
        raise
    return MessageBatchResult(
        added=[MessageOut.model_validate(m) for m in added], skipped=skipped
    )


@router.get("/{conversation_id}/messages", response_model=MessageList, responses=_NOT_FOUND)
def list_messages(
    conversation_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    try:
        items = service.list_messages(db, user_id, conversation_id, limit=limit, offset=offset)
    except service.ConversationNotFound:
        raise _not_found()
    return MessageList(
        items=[MessageOut.model_validate(m) for m in items], limit=limit, offset=offset
    )