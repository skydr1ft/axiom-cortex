"""
Write endpoints for memory capture and review (TASK 22).

The routes only translate HTTP <-> service calls and own the transaction.
The user always comes from the bearer token.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id
from app.core.database import get_db
from app.models.memory_lifecycle import MemoryDomainError, MemoryNotFound
from app.schemas.memory_capture import (
    CandidateListResponse,
    ConflictRequest,
    ConfirmRequest,
    CreateMemoryRequest,
    MemoryActionResponse,
    UpdateProposalRequest,
)
from app.services import evolution_service
from app.services import memory_capture_service as capture

router = APIRouter(
    tags=["memory capture"],
    responses={404: {"description": "Memory not found"}, 409: {"description": "Not allowed now"}},
)


@contextmanager
def _transaction(db: Session):
    """Commit everything or nothing."""
    try:
        yield
        db.commit()
    except MemoryNotFound:
        db.rollback()
        raise HTTPException(status_code=404, detail="Memory not found")
    except capture.SecretContentError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    except MemoryDomainError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception:
        db.rollback()
        raise


def _result(memory, message: str, related=()) -> MemoryActionResponse:
    return MemoryActionResponse.model_validate(
        {"memory": memory, "message": message, "related_confirmed": list(related)},
        from_attributes=True,
    )


@router.post("/memories", response_model=MemoryActionResponse, status_code=201)
def create_memory(
    body: CreateMemoryRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    with _transaction(db):
        memory = capture.create_candidate(
            db, user_id, content=body.content,
            category=body.category.value if body.category else None,
            context=body.context, provider=body.provider,
            capture_method=body.capture_method,
            changes_on=body.changes_on, then_content=body.then_content,
        )
        related = capture.related_confirmed(db, user_id, memory)
    return _result(memory, "Saved as a candidate. It is not searchable until confirmed.", related)


@router.post("/memory-maintenance")
def apply_time_plans(
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    """Updates this user's memories whose planned change date has passed."""
    with _transaction(db):
        updated = evolution_service.apply_due(db, user_id)
    return {"updated": updated}


@router.get("/memory-candidates", response_model=CandidateListResponse)
def list_candidates(
    limit: int = Query(20, ge=1, le=50),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    items = capture.list_candidates(db, user_id, limit=limit)
    return CandidateListResponse.model_validate(
        {"items": items, "limit": limit}, from_attributes=True
    )


@router.post("/memories/{memory_id}/confirm", response_model=MemoryActionResponse)
def confirm_memory(
    memory_id: uuid.UUID,
    body: ConfirmRequest | None = None,
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    with _transaction(db):
        memory = capture.confirm(
            db, user_id, memory_id,
            resolve_conflict=bool(body and body.resolve_conflict),
            keep_both=bool(body and body.keep_both),
        )
    return _result(memory, "Confirmed. It is now searchable.")


@router.post("/memories/{memory_id}/conflicts", response_model=MemoryActionResponse)
def flag_conflict(
    memory_id: uuid.UUID,
    body: ConflictRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    with _transaction(db):
        memory = capture.link_conflict(db, user_id, memory_id, body.memory_id)
    return _result(memory, "Conflict recorded. Confirming this candidate replaces the old memory.")


@router.post("/memories/{memory_id}/reject", response_model=MemoryActionResponse)
def reject_memory(
    memory_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    with _transaction(db):
        memory = capture.reject(db, user_id, memory_id)
    return _result(memory, "Rejected. It is archived and will not be used.")


@router.post(
    "/memories/{memory_id}/update-proposals",
    response_model=MemoryActionResponse,
    status_code=201,
)
def propose_update(
    memory_id: uuid.UUID,
    body: UpdateProposalRequest,
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    with _transaction(db):
        memory = capture.propose_update(
            db, user_id, memory_id, proposed_content=body.proposed_content,
            reason=body.reason, provider=body.provider,
            capture_method=body.capture_method,
            changes_on=body.changes_on, then_content=body.then_content,
        )
    return _result(memory, "Correction saved as a candidate. The original is unchanged.")


@router.post("/memories/{memory_id}/forget", response_model=MemoryActionResponse)
def forget_memory(
    memory_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    with _transaction(db):
        memory = capture.forget(db, user_id, memory_id)
    return _result(
        memory,
        "Archived: it will not be used any more, but it is NOT permanently erased; "
        "the record and its history remain in the database.",
    )