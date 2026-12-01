"""
Memory retrieval service.

Mevcut Memory verisini kullanici-izolasyonlu, deterministik siralamayla
ve pagination ile sorgulayan salt-okunur servis katmani (PHASE 1 - TASK 7).

Bu modul:
- Embedding/vector/semantic search icermez.
- LLM veya extraction cagirmaz.
- API endpoint degildir.
- Yeni tablo/migration gerektirmez.
- N+1'i onlemek icin sources/history/conflict iliskilerini eager-load
  etmez; yalnizca temel Memory satirlarini getirir.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Memory
from app.models.memory_lifecycle import (
    ACTIVE_MEMORY_STATUSES,
    MemoryNotFound,
    validate_memory_status,
    validate_memory_type,
    validate_pagination,
)


def get_memory_by_id(db: Session, user_id: uuid.UUID, memory_id: uuid.UUID) -> Memory:
    """
    Bir kullanicinin belirli bir Memory kaydini getirir.

    Guvenlik: Sorgu HER ZAMAN Memory.user_id == user_id kosulunu icerir.
    Memory hic yoksa VEYA baska bir kullaniciya aitse, AYNI MemoryNotFound
    exception'i firlatilir - boylece cross-user bir memory_id denemesi,
    o Memory'nin var olup olmadigi hakkinda hicbir bilgi sizdirmaz.
    """
    stmt = select(Memory).where(Memory.id == memory_id, Memory.user_id == user_id)
    memory = db.execute(stmt).scalar_one_or_none()
    if memory is None:
        raise MemoryNotFound(f"Memory {memory_id} not found for this user")
    return memory


def list_active_memories(
    db: Session,
    user_id: uuid.UUID,
    *,
    memory_type: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[Memory]:
    """
    Bir kullanicinin AKTIF (CANDIDATE, CONFIRMED, UNCERTAIN, CONFLICTED)
    Memory'lerini getirir. SUPERSEDED ve ARCHIVED varsayilan olarak
    DAHIL EDILMEZ.

    memory_type verilirse yalnizca o type'a ait Memory'ler doner.

    Siralama: last_observed_at DESC, esitlikte created_at DESC (sabit,
    kullanici tarafindan degistirilemez).
    """
    validate_pagination(limit, offset)
    if memory_type is not None:
        validate_memory_type(memory_type)

    conditions = [
        Memory.user_id == user_id,
        Memory.status.in_(ACTIVE_MEMORY_STATUSES),
    ]
    if memory_type is not None:
        conditions.append(Memory.type == memory_type)

    stmt = (
        select(Memory)
        .where(*conditions)
        .order_by(Memory.last_observed_at.desc(), Memory.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.execute(stmt).scalars().all())


def list_memories_by_status(
    db: Session,
    user_id: uuid.UUID,
    status: str,
    *,
    limit: int = 100,
    offset: int = 0,
) -> list[Memory]:
    """
    Bir kullanicinin belirtilen TEK BIR status'teki Memory'lerini getirir.
    SUPERSEDED ve ARCHIVED de dahil olmak uzere herhangi bir gecerli
    status ozellikle istenebilir.

    Guvenlik: Sorgu HER ZAMAN Memory.user_id == user_id kosulunu icerir.

    Siralama: last_observed_at DESC, esitlikte created_at DESC.
    """
    validate_memory_status(status)
    validate_pagination(limit, offset)

    stmt = (
        select(Memory)
        .where(Memory.user_id == user_id, Memory.status == status)
        .order_by(Memory.last_observed_at.desc(), Memory.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.execute(stmt).scalars().all())