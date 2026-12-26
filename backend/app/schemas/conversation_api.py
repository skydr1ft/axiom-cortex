"""Request/response schemas for conversations and messages (TASK 23)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
)

MAX_BATCH = 200


def _no_nul(value: str) -> str:
    if "\x00" in value:  # PostgreSQL text cannot hold it
        raise ValueError("must not contain NUL characters")
    return value


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


Label = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_\-]{1,50}$")]
ExternalId = Annotated[str, StringConstraints(min_length=1, max_length=255), AfterValidator(_no_nul)]
Title = Annotated[str, StringConstraints(max_length=500), AfterValidator(_no_nul)]
# Stored exactly as sent: no trimming of the raw message.
Content = Annotated[
    str,
    StringConstraints(min_length=1, max_length=100_000),
    AfterValidator(_no_nul),
    AfterValidator(_not_blank),
]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConversationCreate(_Body):
    provider: Label
    source_type: Label = "import"
    provider_conversation_id: ExternalId | None = None
    title: Title | None = None
    started_at: AwareDatetime | None = None


class MessageCreate(_Body):
    role: Literal["user", "assistant", "system", "tool"]
    content: Content
    provider_message_id: ExternalId | None = None
    sent_at: AwareDatetime | None = None


class MessageBatch(_Body):
    messages: list[MessageCreate] = Field(min_length=1, max_length=MAX_BATCH)


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    provider: str
    source_type: str
    provider_conversation_id: str | None
    title: str | None
    started_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ConversationList(BaseModel):
    items: list[ConversationOut]
    limit: int
    offset: int


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: str
    content: str
    provider_message_id: str | None
    sequence_index: int
    sent_at: datetime | None
    created_at: datetime


class MessageList(BaseModel):
    items: list[MessageOut]
    limit: int
    offset: int


class MessageBatchResult(BaseModel):
    added: list[MessageOut]
    skipped: int