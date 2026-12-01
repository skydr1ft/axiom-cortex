"""
Memory API response schemas (PHASE 1 - TASK 13).

Bu modul, Memory SQLAlchemy modelinin (app.models.memory.Memory) API
katmanindan disariya nasil sunulacagini tanimlayan Pydantic response
schema'larini icerir.

Bu modul:
- Yeni bir API endpoint veya router ICERMEZ.
- CRUD servisi ICERMEZ.
- Database'e hicbir sekilde yazmaz (Pydantic modelleri saf veri
  dogrulama/serialization nesneleridir, DB baglantisi yoktur).
- Memory modelinin ILISKILERINI (sources, history, superseded_by,
  superseding_memories, conflict_group_members, user) response'a
  TASIMAZ - yalnizca skaler kolonlar expose edilir. Bu, hem gereksiz
  lazy-load sorgularini engeller hem de internal ORM state'ini disari
  sizdirmaz.
- Mevcut domain enum'larini (MemoryType, MemoryStatus - PHASE 1 TASK 6)
  yeniden kullanir; string karsiliklarini burada yeniden tanimlamaz.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.memory_lifecycle import MemoryStatus, MemoryType


class MemoryResponse(BaseModel):
    """
    Bir Memory kaydinin API disariya sunulan gorunumu.

    ORM'den (app.models.memory.Memory) dogrudan uretilebilir:
        MemoryResponse.model_validate(memory_orm_instance)

    Alan listesi, Memory modelinin skaler kolonlariyla birebir
    eslesir (PHASE 1 - TASK 5/6). Iliskiler (sources, history, user,
    superseded_by nesnesi, superseding_memories, conflict_group_members)
    KASITLI OLARAK burada YOKTUR.

    user_id alani bilincli olarak dahil edildi: bu bir secret degildir
    ve user isolation zaten servis katmani tarafindan saglanir (bu
    schema kendisi hicbir izolasyon/yetkilendirme mantigi UYGULAMAZ,
    yalnizca modeldeki mevcut bir alani yansitir).
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    type: MemoryType
    content: str
    structured_data: dict[str, Any] | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    status: MemoryStatus
    first_observed_at: datetime
    last_observed_at: datetime
    last_confirmed_at: datetime | None = None
    superseded_by_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class MemoryListResponse(BaseModel):
    """
    Birden fazla Memory kaydinin sayfalanmis (paginated) gorunumu.

    limit/offset alanlari, mevcut retrieval/query servislerinin
    (PHASE 1 - TASK 7/10/11: list_active_memories, search_memories vb.)
    zaten kullandigi limit/offset sozlesmesini yansitir - burada
    yeniden icat edilmez.

    total alani opsiyoneldir (None varsayilan): mevcut servisler henuz
    bir "toplam kayit sayisi" degeri DONDURMUYOR, bu yuzden burada
    sahte/uydurma bir deger konulmadi. API katmani ileride bir count
    sorgusu eklerse bu alan doldurulabilir; eklemezse None kalir.
    """

    model_config = ConfigDict(from_attributes=True)

    items: list[MemoryResponse]
    limit: int
    offset: int
    total: int | None = None