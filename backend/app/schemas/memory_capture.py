"""Request/response schemas for memory capture and review (TASK 22)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models.memory_lifecycle import MemoryStatus, MemoryType

Content = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Label = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_\-]{1,50}$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateMemoryRequest(_Body):
    content: Content
    category: MemoryType | None = None
    context: Note | None = None
    provider: Label | None = None
    capture_method: Label = "api"
    changes_on: date | None = None
    then_content: Content | None = None


class UpdateProposalRequest(_Body):
    proposed_content: Content
    reason: Note | None = None
    provider: Label | None = None
    capture_method: Label = "api"
    changes_on: date | None = None
    then_content: Content | None = None


class ConfirmRequest(_Body):
    resolve_conflict: bool = Field(default=False, strict=True)
    keep_both: bool = Field(default=False, strict=True)


class ConflictRequest(_Body):
    memory_id: uuid.UUID


class MemorySummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    content: str
    type: MemoryType
    status: MemoryStatus
    confidence: float
    created_at: datetime
    update_of_id: uuid.UUID | None = None


class MemoryActionResponse(BaseModel):
    memory: MemorySummary
    message: str
    related_confirmed: list[MemorySummary] = []


class CandidateItem(BaseModel):
    memory: MemorySummary
    context: str | None = None
    provider: str | None = None
    capture_method: str | None = None
    replaces: MemorySummary | None = None
    stale: bool = False
    conflicts_with: list[uuid.UUID] = []
    related: list[MemorySummary] = []


class CandidateListResponse(BaseModel):
    items: list[CandidateItem]
    limit: int