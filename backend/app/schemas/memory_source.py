"""
MemorySource API response schemas (PHASE 1 - TASK 15).

Memory ile onu destekleyen ham kaynaklar (Message, Conversation, manuel
girisler) arasindaki provenance kaydinin API disariya sunulan gorunumu.
Yalnizca MemorySource modelinin (app.models.memory_source.MemorySource,
PHASE 1 - TASK 5) skaler kolonlarini icerir; iliski (memory, message,
conversation) nesnelerini TASIMAZ.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class MemorySourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    memory_id: uuid.UUID
    source_type: str
    message_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    extraction_confidence: float = Field(ge=0.0, le=1.0)
    observed_at: datetime
    created_at: datetime


class MemorySourceListResponse(BaseModel):
    """
    total alani, get_memory_sources() ayrica bir count sorgusu
    yapmadigi icin KASITLI OLARAK None kalir - uydurulmaz
    (PHASE 1 - TASK 13/15 karari ile tutarli).
    """

    model_config = ConfigDict(from_attributes=True)

    items: list[MemorySourceResponse]
    limit: int
    offset: int
    total: int | None = None