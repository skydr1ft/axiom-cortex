"""
Explicit memory capture and review (TASK 22).

Built on the existing lifecycle (memory_service): nothing here invents new
statuses or writes history in a different way. Like the other services it
only flushes; the caller owns commit/rollback, so each operation is atomic.

  create / propose update -> CANDIDATE
  confirm                 -> CONFIRMED (and the replaced memory SUPERSEDED)
  reject                  -> ARCHIVED (history: review_decision=rejected)
  forget                  -> ARCHIVED (history: review_decision=forgotten)

Conflicts are only raised for something structural and certain: two or more
pending proposals that replace the same memory. Different content alone is
never treated as a contradiction.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ConflictGroup, ConflictGroupMember, Memory, MemoryHistory
from app.models.memory_lifecycle import (
    ConflictGroupStatus,
    MemoryDomainError,
    MemoryNotFound,
    MemorySourceType,
    MemoryStatus,
    MemoryType,
    validate_pagination,
)
from app.services import evolution_service as evolution
from app.services.memory_query_service import search_memories
from app.services.memory_service import (
    archive_memory,
    create_memory,
    create_memory_source,
    supersede_memory,
    transition_memory_status,
)

# The user asked for it explicitly; it is still unreviewed.
CANDIDATE_CONFIDENCE = 0.8

_SECRET_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        r"\bsk-[A-Za-z0-9_\-]{16,}",
        r"\bgh[pousr]_[A-Za-z0-9]{30,}",
        r"\bAKIA[0-9A-Z]{16}\b",
        r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.",
        r"[a-z]+://[^/\s:@]+:[^/\s@]+@",
        r"\b(password|passwd|parola|şifre|sifre|api[ _-]?key|secret[ _-]?key|"
        r"access[ _-]?token|refresh[ _-]?token|recovery code|kurtarma kodu)\w*"
        r"\s*(=|:|\bis\b)\s*\S{4,}",
        r"\b(token|secret)\s*[=:]\s*\S{8,}",
        r"\bpin( code)?\s*(=|:|\bis\b)\s*\d{4,}",
        r"\b(password|parola|şifre|sifre)\w*\s+\S*\d{3,}\S*",
    )
]


class CaptureError(MemoryDomainError):
    """The request is valid but the current state does not allow it."""


class SecretContentError(MemoryDomainError):
    """The text looks like a credential and must not be stored."""


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    text = text.strip()
    if any(p.search(text) for p in _SECRET_PATTERNS):
        raise SecretContentError(
            "This looks like a password, key or other secret. It was not saved."
        )
    return text or None


def _normalized(text: str) -> str:
    return " ".join(text.split()).lower()


def _find_duplicate(db: Session, user_id: uuid.UUID, content: str) -> Memory | None:
    stored = func.lower(func.btrim(func.regexp_replace(Memory.content, r"\s+", " ", "g")))
    return db.execute(
        select(Memory)
        .where(
            Memory.user_id == user_id,
            Memory.status.in_(
                [MemoryStatus.CANDIDATE.value, MemoryStatus.CONFIRMED.value]
            ),
            stored == _normalized(content),
        )
        .limit(1)
    ).scalar_one_or_none()


def _locked(db: Session, user_id: uuid.UUID, memory_id: uuid.UUID) -> Memory:
    """Owner-scoped row lock. Missing and foreign memories look the same."""
    memory = db.execute(
        select(Memory)
        .where(Memory.id == memory_id, Memory.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if memory is None:
        raise MemoryNotFound("Memory not found")
    return memory


def _locked_with_original(
    db: Session, user_id: uuid.UUID, memory_id: uuid.UUID
) -> tuple[Memory, Memory | None]:
    """
    Lock a memory and, for a proposal, the memory it replaces. The replaced one
    is always locked first, so confirm/reject/forget of competing proposals
    run one after another without deadlocking.
    """
    original_id = db.execute(
        select(Memory.update_of_id).where(
            Memory.id == memory_id, Memory.user_id == user_id
        )
    ).scalar_one_or_none()
    original = _locked(db, user_id, original_id) if original_id else None
    return _locked(db, user_id, memory_id), original


def _pending_proposals(db: Session, original_id: uuid.UUID) -> list[Memory]:
    return list(
        db.execute(
            select(Memory)
            .where(
                Memory.update_of_id == original_id,
                Memory.status == MemoryStatus.CANDIDATE.value,
            )
            .order_by(Memory.created_at, Memory.id)
        ).scalars()
    )


def _open_conflict(db: Session, memory_id: uuid.UUID) -> ConflictGroup | None:
    return db.execute(
        select(ConflictGroup)
        .join(ConflictGroupMember)
        .where(
            ConflictGroupMember.memory_id == memory_id,
            ConflictGroup.status == ConflictGroupStatus.UNRESOLVED.value,
        )
        .limit(1)
    ).scalar_one_or_none()


def _close_conflict(group: ConflictGroup, status: ConflictGroupStatus, note: str) -> None:
    group.status = status.value
    group.resolution_note = note
    group.resolved_at = datetime.now(timezone.utc)


def _record_decision(db: Session, memory: Memory, decision: str) -> None:
    db.add(
        MemoryHistory(
            memory_id=memory.id,
            field_changed="review_decision",
            old_value=None,
            new_value=decision,
            change_reason=f"user_{decision}",
        )
    )
    db.flush()


def _new_candidate(
    db: Session,
    user_id: uuid.UUID,
    *,
    content: str,
    type: str,
    note: dict,
    provider: str | None,
    capture_method: str,
) -> Memory:
    now = datetime.now(timezone.utc)
    memory = create_memory(
        db,
        user_id=user_id,
        type=type,
        content=content,
        confidence=CANDIDATE_CONFIDENCE,
        first_observed_at=now,
        last_observed_at=now,
        status=MemoryStatus.CANDIDATE.value,
        structured_data={k: v for k, v in note.items() if v} or None,
    )
    # No conversation or message is stored, so none is referenced.
    source = create_memory_source(
        db,
        memory=memory,
        source_type=MemorySourceType.MANUAL_INPUT.value,
        extraction_confidence=1.0,
        observed_at=now,
    )
    source.provider = provider
    source.capture_method = capture_method
    db.flush()
    return memory


def related_confirmed(db: Session, user_id: uuid.UUID, memory: Memory) -> list[Memory]:
    """
    Word-stem overlap hints for the reviewer. These are NOT conflicts; the
    user's AI reads them and decides whether to flag one.
    """
    stems = sorted(
        {w[:4] for w in re.findall(r"\w+", memory.content.lower())
         if len(w) >= 4 and w not in ("user", "kullanıcı")},
        key=lambda x: (-len(x), x),
    )[:8]
    found: dict[uuid.UUID, Memory] = {}
    for stem in stems:
        for other in search_memories(
            db, user_id, query=stem, status=MemoryStatus.CONFIRMED.value, limit=5
        ):
            if other.id != memory.id:
                found.setdefault(other.id, other)
    return list(found.values())[:8]


def create_candidate(
    db: Session,
    user_id: uuid.UUID,
    *,
    content: str,
    category: str | None = None,
    context: str | None = None,
    provider: str | None = None,
    capture_method: str = "api",
    changes_on: date | None = None,
    then_content: str | None = None,
) -> Memory:
    content, context = _clean(content), _clean(context)
    then_content = _clean(then_content)
    if not content:
        raise CaptureError("Content must not be empty.")
    duplicate = _find_duplicate(db, user_id, content)
    if duplicate is not None:
        raise CaptureError(
            f"Already saved as memory {duplicate.id} ({duplicate.status})."
        )
    memory = _new_candidate(
        db, user_id, content=content, type=category or MemoryType.FACT.value,
        note={"context": context}, provider=provider, capture_method=capture_method,
    )
    evolution.set_plan(memory, changes_on, then_content)
    db.flush()
    return memory


def propose_update(
    db: Session,
    user_id: uuid.UUID,
    memory_id: uuid.UUID,
    *,
    proposed_content: str,
    reason: str | None = None,
    provider: str | None = None,
    capture_method: str = "api",
    changes_on: date | None = None,
    then_content: str | None = None,
) -> Memory:
    content, reason = _clean(proposed_content), _clean(reason)
    then_content = _clean(then_content)
    original = _locked(db, user_id, memory_id)  # also serializes proposals
    if original.status != MemoryStatus.CONFIRMED.value:
        raise CaptureError(
            f"Only confirmed memories can be corrected (this one is {original.status})."
        )
    if not content:
        raise CaptureError("Content must not be empty.")
    duplicate = _find_duplicate(db, user_id, content)
    if duplicate is not None:
        raise CaptureError(
            f"Already saved as memory {duplicate.id} ({duplicate.status})."
        )
    proposal = _new_candidate(
        db, user_id, content=content, type=original.type,
        note={"reason": reason}, provider=provider, capture_method=capture_method,
    )
    proposal.update_of_id = original.id
    evolution.set_plan(proposal, changes_on, then_content)
    db.flush()

    _group_competing(db, user_id, original)
    return proposal


def _group_competing(db: Session, user_id: uuid.UUID, original: Memory) -> None:
    """Two or more pending replacements of one memory form a conflict group."""
    proposals = _pending_proposals(db, original.id)
    if len(proposals) > 1:
        group = _open_conflict(db, original.id)
        if group is None:
            group = ConflictGroup(user_id=user_id)
            db.add(group)
            db.flush()
        known = set(
            db.execute(
                select(ConflictGroupMember.memory_id).where(
                    ConflictGroupMember.conflict_group_id == group.id
                )
            ).scalars()
        )
        for member in [original, *proposals]:
            if member.id not in known:
                db.add(ConflictGroupMember(conflict_group_id=group.id, memory_id=member.id))
        db.flush()


def link_conflict(
    db: Session, user_id: uuid.UUID, candidate_id: uuid.UUID, memory_id: uuid.UUID
) -> Memory:
    """
    Records that a candidate contradicts a confirmed memory: confirming the
    candidate will replace it, and its time plan is on hold meanwhile.
    """
    original = _locked(db, user_id, memory_id)
    candidate = _locked(db, user_id, candidate_id)
    if candidate.id == original.id or candidate.status != MemoryStatus.CANDIDATE.value:
        raise CaptureError("Only a pending candidate can be marked as conflicting.")
    if original.status != MemoryStatus.CONFIRMED.value:
        raise CaptureError(f"Only a confirmed memory can be contradicted (this one is {original.status}).")
    if candidate.update_of_id not in (None, original.id):
        raise CaptureError("This candidate already replaces another memory.")
    candidate.update_of_id = original.id
    db.flush()
    _group_competing(db, user_id, original)
    return candidate


def list_candidates(db: Session, user_id: uuid.UUID, *, limit: int = 20) -> list[dict]:
    validate_pagination(limit, 0)
    candidates = db.execute(
        select(Memory)
        .where(
            Memory.user_id == user_id,
            Memory.status == MemoryStatus.CANDIDATE.value,
        )
        .order_by(Memory.created_at.desc(), Memory.id)
        .limit(limit)
    ).scalars()
    result = []
    for memory in candidates:
        replaces = None
        competing: list[uuid.UUID] = []
        if memory.update_of_id is not None:
            replaces = db.get(Memory, memory.update_of_id)
            if _open_conflict(db, memory.id) is not None:
                competing = [
                    p.id for p in _pending_proposals(db, memory.update_of_id)
                    if p.id != memory.id
                ]
        source = memory.sources[0] if memory.sources else None
        note = memory.structured_data or {}
        result.append(
            {
                "memory": memory,
                "context": note.get("context") or note.get("reason"),
                "provider": source.provider if source else None,
                "capture_method": source.capture_method if source else None,
                "replaces": replaces,
                "stale": replaces is not None
                and replaces.status != MemoryStatus.CONFIRMED.value,
                "conflicts_with": competing,
                "related": [] if replaces else related_confirmed(db, user_id, memory),
            }
        )
    return result


def confirm(
    db: Session,
    user_id: uuid.UUID,
    memory_id: uuid.UUID,
    *,
    resolve_conflict: bool = False,
    keep_both: bool = False,
) -> Memory:
    memory, original = _locked_with_original(db, user_id, memory_id)
    if memory.status == MemoryStatus.CONFIRMED.value and evolution.is_estimated(memory):
        # The user says the time-based estimate is right.
        evolution.clear_estimate(memory)
        evolution.set_confidence(db, memory, evolution.USER_CONFIRMED, "user_confirmed")
        memory.last_confirmed_at = datetime.now(timezone.utc)
        db.flush()
        return memory
    if memory.status != MemoryStatus.CANDIDATE.value:
        raise CaptureError(f"Only candidates can be confirmed (this one is {memory.status}).")

    if original is not None and keep_both:
        # The user says both are true: nothing is replaced.
        group = _open_conflict(db, memory.id)
        memory.update_of_id = None
        db.flush()
        if group is not None and len(_pending_proposals(db, original.id)) < 2:
            _close_conflict(group, ConflictGroupStatus.DISMISSED, "User kept both")
        db.add(MemoryHistory(
            memory_id=memory.id, field_changed="conflict_resolution",
            old_value=str(original.id), new_value="kept_both", change_reason="user_kept_both",
        ))
        original = None

    group = None
    competing: list[Memory] = []
    if original is not None:
        if original.status != MemoryStatus.CONFIRMED.value:
            raise CaptureError(
                f"The memory this would replace is now {original.status}. "
                "Reject this proposal and make a new one if still needed."
            )
        group = _open_conflict(db, memory.id)
        if group is not None:
            competing = [p for p in _pending_proposals(db, original.id) if p.id != memory.id]
            if competing and not resolve_conflict:
                others = ", ".join(str(p.id) for p in competing)
                raise CaptureError(
                    f"Conflicting proposals exist ({others}). Ask the user which one is "
                    "correct, then confirm it with resolve_conflict=true."
                )

    transition_memory_status(db, memory, MemoryStatus.CONFIRMED.value)
    memory.last_confirmed_at = datetime.now(timezone.utc)
    evolution.set_confidence(
        db, memory, max(memory.confidence, evolution.USER_CONFIRMED), "user_confirmed"
    )
    if original is not None:
        supersede_memory(db, original, memory)
        for other in competing:
            archive_memory(db, other)
            _record_decision(db, other, "rejected")
        if group is not None:
            _close_conflict(
                group, ConflictGroupStatus.RESOLVED_BY_USER, f"User chose {memory.id}"
            )
    db.flush()
    return memory


def reject(db: Session, user_id: uuid.UUID, memory_id: uuid.UUID) -> Memory:
    memory, _ = _locked_with_original(db, user_id, memory_id)
    if memory.status != MemoryStatus.CANDIDATE.value:
        raise CaptureError(f"Only candidates can be rejected (this one is {memory.status}).")
    group = _open_conflict(db, memory.id)
    archive_memory(db, memory)
    _record_decision(db, memory, "rejected")
    if group is not None and len(_pending_proposals(db, memory.update_of_id)) < 2:
        _close_conflict(group, ConflictGroupStatus.DISMISSED, "Proposal rejected by user")
    db.flush()
    return memory


def forget(db: Session, user_id: uuid.UUID, memory_id: uuid.UUID) -> Memory:
    """Archive (not erase). Pending corrections of it are archived too."""
    memory, _ = _locked_with_original(db, user_id, memory_id)
    if memory.status not in (MemoryStatus.CONFIRMED.value, MemoryStatus.CANDIDATE.value):
        raise CaptureError(f"This memory is already inactive or locked ({memory.status}).")
    group = _open_conflict(db, memory.id)
    for proposal in _pending_proposals(db, memory.id):
        archive_memory(db, proposal)
        _record_decision(db, proposal, "rejected")
    archive_memory(db, memory)
    _record_decision(db, memory, "forgotten")
    if group is not None and (
        memory.update_of_id is None
        or len(_pending_proposals(db, memory.update_of_id)) < 2
    ):
        _close_conflict(group, ConflictGroupStatus.DISMISSED, "Memory forgotten by user")
    db.flush()
    return memory