"""Endpoint for proposing memories from a stored conversation (TASK 24)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id
from app.core.database import get_db
from app.models.memory_lifecycle import MemoryDomainError, MemoryType
from app.schemas.memory_capture import MemoryActionResponse, MemorySummary
from app.services import extraction_service
from app.services.memory_capture_service import related_confirmed
from app.services.conversation_service import ConversationNotFound
from app.services.memory_capture_service import SecretContentError

router = APIRouter(tags=["memory extraction"])

_Content = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
_Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
_Label = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_\-]{1,50}$")]


class ExtractedMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: _Content
    message_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)
    category: MemoryType | None = None
    context: _Note | None = None
    provider: _Label | None = None
    capture_method: _Label = "api"
    changes_on: date | None = None
    then_content: _Content | None = None


@router.post(
    "/conversations/{conversation_id}/memory-candidates",
    response_model=MemoryActionResponse,
    status_code=201,
    responses={404: {"description": "Conversation not found"},
               409: {"description": "Not allowed"}},
)
def propose_memory(
    conversation_id: uuid.UUID,
    body: ExtractedMemoryRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    try:
        memory, known = extraction_service.propose_from_conversation(
            db, user_id, conversation_id,
            content=body.content, message_ids=body.message_ids,
            category=body.category.value if body.category else None,
            context=body.context, provider=body.provider,
            capture_method=body.capture_method,
            changes_on=body.changes_on, then_content=body.then_content,
        )
        related = [] if known else related_confirmed(db, user_id, memory)
        db.commit()
    except ConversationNotFound:
        db.rollback()
        raise HTTPException(status_code=404, detail="Conversation not found")
    except SecretContentError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    except MemoryDomainError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception:
        db.rollback()
        raise
    return MemoryActionResponse(
        memory=MemorySummary.model_validate(memory),
        related_confirmed=[MemorySummary.model_validate(m) for m in related],
        message=(
            "Already known; the new evidence was recorded."
            if known else "Saved as a candidate. The user must confirm it."
        ),
    )