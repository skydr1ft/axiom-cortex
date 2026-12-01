"""
Read-only Memory API endpoint'leri (PHASE 1 - TASK 14, genisletildi
PHASE 1 - TASK 15, kontrat stabilizasyonu PHASE 1 - TASK 16).

Bu modul, mevcut servis katmanini (memory_retrieval_service,
memory_query_service, memory_source_service, memory_history_service)
ve Pydantic response schema'larini kullanarak Memory ve iliskili
provenance/audit verisini FastAPI uzerinden READ-ONLY olarak disari
acar.

Bu router:
- Hicbir yazma (create/update/delete) endpoint'i ICERMEZ.
- Kendi SQL sorgusu YAZMAZ - tum veritabani erisimi mevcut service
  layer uzerinden yapilir.
- Kullanici kimligini get_current_user_id (app.api.deps) uzerinden
  alir - bu GERCEK BIR AUTHENTICATION SISTEMI DEGILDIR, bkz.
  app/api/deps.py docstring'i. user_id ASLA path veya query
  parametresinden alinmaz.
- /memories/{memory_id}/sources ve /memories/{memory_id}/history
  endpoint'leri, ownership dogrulamasini KENDILERI TEKRARLAMAZ -
  get_memory_sources() ve get_memory_history() zaten icten
  get_memory_by_id() cagirip MemoryNotFound firlatiyor (TASK 8/9),
  bu router yalnizca bu exception'i 404'e cevirir.

PHASE 1 - TASK 16 degisiklikleri (yalnizca kontrat/dokumantasyon,
davranis DEGISMEDI):
- limit/offset Query tanimlarina ge/le sinirlari eklendi (MAX_PAGE_SIZE
  servis sabitinden okunuyor) - gecersiz degerler hala 422 donuyor,
  yalnizca hangi katmanin reddettigi degisti ve OpenAPI artik dogru
  siniri belgeliyor.
- memory_id-tabanli uc endpoint'in route decorator'larina
  responses={404: ...} eklendi - HTTPException(404) zaten firlatiliyordu,
  bu yalnizca OpenAPI semasinda ACIKCA belgelenmesini sagliyor.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user_id
from app.core.database import get_db
from app.models.memory_lifecycle import (
    MAX_PAGE_SIZE,
    InvalidMemoryConfidence,
    InvalidMemoryPagination,
    InvalidMemoryStatusTransition,
    InvalidMemoryType,
    MemoryNotFound,
    MemoryStatus,
    MemoryType,
)
from app.schemas.memory import MemoryListResponse, MemoryResponse
from app.schemas.memory_history import MemoryHistoryListResponse, MemoryHistoryResponse
from app.schemas.memory_source import MemorySourceListResponse, MemorySourceResponse
from app.services.memory_history_service import get_memory_history
from app.services.memory_query_service import search_memories
from app.services.memory_retrieval_service import get_memory_by_id
from app.services.memory_source_service import get_memory_sources

router = APIRouter(tags=["memories"])

_MEMORY_NOT_FOUND_RESPONSE = {404: {"description": "Memory not found"}}


@router.get(
    "/memories/{memory_id}",
    response_model=MemoryResponse,
    responses=_MEMORY_NOT_FOUND_RESPONSE,
)
def get_memory_detail(
    memory_id: uuid.UUID,
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> MemoryResponse:
    """
    Belirli bir Memory kaydini getirir. Yalnizca cagiran kullaniciya
    ait Memory dondurulur; bulunamayan veya baska kullaniciya ait bir
    memory_id icin (aradaki fark aciga cikmadan, ayni sekilde) 404
    dondurulur.
    """
    try:
        memory = get_memory_by_id(db, user_id, memory_id)
    except MemoryNotFound:
        raise HTTPException(status_code=404, detail="Memory not found")
    return MemoryResponse.model_validate(memory)


@router.get("/memories", response_model=MemoryListResponse)
def list_memories(
    q: str | None = Query(None, description="Case-insensitive content search"),
    status: MemoryStatus | None = Query(None),
    memory_type: MemoryType | None = Query(None, alias="type"),
    min_confidence: float | None = Query(None),
    limit: int = Query(50, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> MemoryListResponse:
    """
    Cagiran kullanicinin Memory kayitlarini, opsiyonel metin arama ve
    filtrelerle (status, type, min_confidence) birlikte sayfalanmis
    sekilde getirir.

    Siralama servis katmaninda (search_memories) sabittir, burada
    degistirilemez veya parametrize edilmez. total alani gercekten
    hesaplanmadigi icin None kalir (uydurulmaz).
    """
    try:
        results = search_memories(
            db,
            user_id,
            query=q,
            status=status,
            memory_type=memory_type,
            min_confidence=min_confidence,
            limit=limit,
            offset=offset,
        )
    except (
        InvalidMemoryPagination,
        InvalidMemoryConfidence,
        InvalidMemoryStatusTransition,
        InvalidMemoryType,
    ) as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    items = [MemoryResponse.model_validate(memory) for memory in results]
    return MemoryListResponse(items=items, limit=limit, offset=offset, total=None)


@router.get(
    "/memories/{memory_id}/sources",
    response_model=MemorySourceListResponse,
    responses=_MEMORY_NOT_FOUND_RESPONSE,
)
def list_memory_sources(
    memory_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> MemorySourceListResponse:
    """
    Bir Memory'nin provenance (MemorySource) kayitlarini getirir.

    Ownership: get_memory_sources() icten get_memory_by_id() cagirir -
    memory yoksa veya baska kullaniciya aitse MemoryNotFound firlatir,
    burada 404'e cevrilir (var/yok ayrimi disari sizmaz).

    Siralama: observed_at DESC, created_at DESC (servis sozlesmesi,
    TASK 8 - burada degistirilmez).
    """
    try:
        sources = get_memory_sources(
            db, user_id, memory_id, limit=limit, offset=offset
        )
    except MemoryNotFound:
        raise HTTPException(status_code=404, detail="Memory not found")
    except InvalidMemoryPagination as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    items = [MemorySourceResponse.model_validate(s) for s in sources]
    return MemorySourceListResponse(items=items, limit=limit, offset=offset, total=None)


@router.get(
    "/memories/{memory_id}/history",
    response_model=MemoryHistoryListResponse,
    responses=_MEMORY_NOT_FOUND_RESPONSE,
)
def list_memory_history(
    memory_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0),
    user_id: uuid.UUID = Depends(get_current_user_id),
    db: Session = Depends(get_db),
) -> MemoryHistoryListResponse:
    """
    Bir Memory'nin append-only audit gecmisini (MemoryHistory) getirir.

    Ownership: get_memory_history() icten get_memory_by_id() cagirir -
    memory yoksa veya baska kullaniciya aitse MemoryNotFound firlatir,
    burada 404'e cevrilir.

    Siralama: changed_at DESC, id DESC (servis sozlesmesi, TASK 9 -
    bilincli olarak korunuyor, bkz. TASK 15 raporu).
    """
    try:
        history_entries = get_memory_history(
            db, user_id, memory_id, limit=limit, offset=offset
        )
    except MemoryNotFound:
        raise HTTPException(status_code=404, detail="Memory not found")
    except InvalidMemoryPagination as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    items = [MemoryHistoryResponse.model_validate(h) for h in history_entries]
    return MemoryHistoryListResponse(
        items=items, limit=limit, offset=offset, total=None
    )