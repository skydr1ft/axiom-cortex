"""
Storing and reading raw conversations (TASK 23).

Secrets in titles and message text are masked before anything is stored.

Every function is scoped to one user. Like the other services it only
flushes; the caller commits.

Importing the same data twice is safe when the provider's ids are sent:
a conversation is matched by (user, provider, provider_conversation_id) and
a message by (conversation, provider_message_id). Messages without an id
cannot be recognized and are appended again.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.redaction import redact
from app.models import Conversation, Message


class ConversationNotFound(Exception):
    """Missing and foreign conversations look the same."""


def get_conversation(
    db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, *, lock: bool = False
) -> Conversation:
    query = select(Conversation).where(
        Conversation.id == conversation_id, Conversation.user_id == user_id
    )
    if lock:
        query = query.with_for_update()
    conversation = db.execute(query).scalar_one_or_none()
    if conversation is None:
        raise ConversationNotFound("Conversation not found")
    return conversation


def create_conversation(
    db: Session,
    user_id: uuid.UUID,
    *,
    provider: str,
    source_type: str = "import",
    provider_conversation_id: str | None = None,
    title: str | None = None,
    started_at=None,
) -> tuple[Conversation, bool]:
    """Returns (conversation, created). An existing one is left unchanged."""
    if provider_conversation_id is not None:
        existing = db.execute(
            select(Conversation).where(
                Conversation.user_id == user_id,
                Conversation.provider == provider,
                Conversation.provider_conversation_id == provider_conversation_id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing, False
    conversation = Conversation(
        user_id=user_id,
        provider=provider,
        source_type=source_type,
        provider_conversation_id=provider_conversation_id,
        title=redact(title)[:500] if title is not None else None,
        started_at=started_at,
    )
    db.add(conversation)
    db.flush()
    return conversation, True


def list_conversations(
    db: Session, user_id: uuid.UUID, *, limit: int = 50, offset: int = 0
) -> list[Conversation]:
    return list(
        db.execute(
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc(), Conversation.id)
            .limit(limit)
            .offset(offset)
        ).scalars()
    )


def add_messages(
    db: Session, user_id: uuid.UUID, conversation_id: uuid.UUID, messages: list[dict]
) -> tuple[list[Message], int]:
    """Appends in the given order. Returns (added, skipped_as_already_stored)."""
    # The row lock makes sequence numbers safe under concurrent appends.
    conversation = get_conversation(db, user_id, conversation_id, lock=True)
    incoming = [m["provider_message_id"] for m in messages if m.get("provider_message_id")]
    known: set[str] = set()
    if incoming:
        known = set(
            db.execute(
                select(Message.provider_message_id).where(
                    Message.conversation_id == conversation.id,
                    Message.provider_message_id.in_(incoming),
                )
            ).scalars()
        )
    last = db.execute(
        select(func.max(Message.sequence_index)).where(
            Message.conversation_id == conversation.id
        )
    ).scalar()
    next_index = 0 if last is None else last + 1

    added, skipped = [], 0
    for data in messages:
        external_id = data.get("provider_message_id")
        if external_id is not None:
            if external_id in known:
                skipped += 1
                continue
            known.add(external_id)
        message = Message(
            conversation_id=conversation.id,
            sequence_index=next_index,
            **{**data, "content": redact(data["content"])},
        )
        next_index += 1
        db.add(message)
        added.append(message)
    if added:
        conversation.updated_at = func.now()
    db.flush()
    return added, skipped


def list_messages(
    db: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> list[Message]:
    conversation = get_conversation(db, user_id, conversation_id)
    return list(
        db.execute(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.sequence_index)
            .limit(limit)
            .offset(offset)
        ).scalars()
    )