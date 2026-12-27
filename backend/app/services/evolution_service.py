"""
Confidence changes and time-bound memories (TASK 25, Phase 5).

Confidence: extracted 0.60, explicit 0.80, confirmed by the user 0.95,
repeated in another conversation +0.10 (max 0.99). It never decays.

Time plan: a memory may say "on this date it becomes <text>". When the date
has passed, the confirmed memory is superseded by that text, marked as an
ESTIMATE with low confidence. What the user says always wins: a correction
replaces the memory (and its plan), and a pending correction blocks it.

Like the other services this only flushes; the caller commits.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Memory, MemoryHistory
from app.models.memory_lifecycle import MemorySourceType, MemoryStatus
from app.services.memory_service import (
    create_memory,
    create_memory_source,
    supersede_memory,
    transition_memory_status,
)

USER_CONFIRMED = 0.95
REPEAT_STEP = 0.10
MAX_CONFIDENCE = 0.99
ESTIMATED = 0.50


def set_confidence(db: Session, memory: Memory, value: float, reason: str) -> None:
    value = round(min(value, MAX_CONFIDENCE), 2)
    if value == memory.confidence:
        return
    db.add(
        MemoryHistory(
            memory_id=memory.id,
            field_changed="confidence",
            old_value=str(memory.confidence),
            new_value=str(value),
            change_reason=reason,
        )
    )
    memory.confidence = value
    db.flush()


def is_estimated(memory: Memory) -> bool:
    return bool((memory.structured_data or {}).get("estimated"))


def clear_estimate(memory: Memory) -> None:
    note = {k: v for k, v in (memory.structured_data or {}).items() if k != "estimated"}
    memory.structured_data = note or None


def set_plan(memory: Memory, changes_on: date | None, then_content: str | None) -> None:
    """Both values or neither; the caller has already screened the text."""
    if changes_on is None or then_content is None:
        return
    memory.review_after = datetime.combine(changes_on, time.min, tzinfo=timezone.utc)
    memory.expected_content = then_content


def apply_due(db: Session, user_id: uuid.UUID, *, now: datetime | None = None) -> int:
    """Supersedes every due memory of this user. Returns how many changed."""
    from app.services.memory_capture_service import _find_duplicate

    now = now or datetime.now(timezone.utc)
    due = list(
        db.execute(
            select(Memory)
            .where(
                Memory.user_id == user_id,
                Memory.status == MemoryStatus.CONFIRMED.value,
                Memory.review_after <= now,
                Memory.expected_content.is_not(None),
            )
            .order_by(Memory.review_after, Memory.id)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        ).scalars()
    )
    changed = 0
    for old in due:
        pending = db.execute(
            select(Memory.id)
            .where(
                Memory.update_of_id == old.id,
                Memory.status == MemoryStatus.CANDIDATE.value,
            )
            .limit(1)
        ).first()
        if pending is not None:
            continue  # the user's own correction is waiting for review
        new = _find_duplicate(db, user_id, old.expected_content)
        if new is not None and (new.id == old.id or new.status != MemoryStatus.CONFIRMED.value):
            continue
        if new is None:
            new = create_memory(
                db,
                user_id=user_id,
                type=old.type,
                content=old.expected_content,
                confidence=ESTIMATED,
                first_observed_at=old.review_after,
                last_observed_at=old.review_after,
                status=MemoryStatus.CANDIDATE.value,
                structured_data={"estimated": True},
            )
            source = create_memory_source(
                db,
                memory=new,
                source_type=MemorySourceType.DERIVED.value,
                extraction_confidence=ESTIMATED,
                observed_at=now,
            )
            source.capture_method = "time_plan"
            transition_memory_status(db, new, MemoryStatus.CONFIRMED.value)
        supersede_memory(db, old, new)
        changed += 1
    db.flush()
    return changed
