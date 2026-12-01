"""
MemoryHistory API response schemas (PHASE 1 - TASK 15).

Bir Memory'nin append-only audit gecmisinin (app.models.memory_history.
MemoryHistory, PHASE 1 - TASK 5/9) API disariya sunulan gorunumu.
Yalnizca skaler kolonlar icerir; memory iliski nesnesini TASIMAZ.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class MemoryHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    memory_id: uuid.UUID
    field_changed: str
    old_value: str | None = None
    new_value: str | None = None
    changed_at: datetime
    change_reason: str


class MemoryHistoryListResponse(BaseModel):
    """
    total alani KASITLI OLARAK None kalir - get_memory_history() ayrica
    bir count sorgusu yapmaz, uydurma deger konulmaz.

    Siralama (changed_at DESC, id DESC - en yeni once) servis
    katmaninin mevcut sozlesmesidir (PHASE 1 - TASK 9); bu router
    tarafindan degistirilmez, bkz. TASK 15 raporundaki "ONCE KARAR
    GEREKTIREN NOKTA".
    """

    model_config = ConfigDict(from_attributes=True)

    items: list[MemoryHistoryResponse]
    limit: int
    offset: int
    total: int | None = None