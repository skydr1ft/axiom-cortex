"""
Memory candidates extracted from a stored conversation (TASK 24, Phase 4).

The reading is done by the user's own AI client; this service only records
what it proposes. Every proposal must point at real messages of the user's
own conversation, and it always starts as a CANDIDATE.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Memory, Message
from app.models.memory_lifecycle import MemorySourceType, MemoryStatus, MemoryType
from app.services.conversation_service import get_conversation
from app.services.memory_capture_service import CaptureError, _clean, _find_duplicate
from app.services.memory_service import create_memory, create_memory_source

# Inferred from a conversation: less certain than an explicit "remember this".
EXTRACTED_CONFIDENCE = 0.6


def propose_from_conversation(
    db: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    content: str,
    message_ids: list[uuid.UUID],
    category: str | None = None,
    context: str | None = None,
    provider: str | None = None,
    capture_method: str = "api",
) -> Memory:
    content, context = _clean(content), _clean(context)
    if not content:
        raise CaptureError("Content must not be empty.")
    conversation = get_conversation(db, user_id, conversation_id)
    wanted = set(message_ids)
    messages = list(
        db.execute(
            select(Message)
            .where(Message.conversation_id == conversation.id, Message.id.in_(wanted))
            .order_by(Message.sequence_index)
        ).scalars()
    )
    if not wanted or len(messages) != len(wanted):
        raise CaptureError("Every source message must belong to this conversation.")
    duplicate = _find_duplicate(db, user_id, content)
    if duplicate is not None:
        raise CaptureError(f"Already saved as memory {duplicate.id} ({duplicate.status}).")

    times = [m.sent_at or m.created_at for m in messages]
    memory = create_memory(
        db,
        user_id=user_id,
        type=category or MemoryType.FACT.value,
        content=content,
        confidence=EXTRACTED_CONFIDENCE,
        first_observed_at=min(times),
        last_observed_at=max(times),
        status=MemoryStatus.CANDIDATE.value,
        structured_data={"context": context} if context else None,
    )
    for message, observed_at in zip(messages, times):
        source = create_memory_source(
            db,
            memory=memory,
            source_type=MemorySourceType.MESSAGE.value,
            extraction_confidence=EXTRACTED_CONFIDENCE,
            observed_at=observed_at,
            message=message,
        )
        source.provider = provider
        source.capture_method = capture_method
    db.flush()
    return memory