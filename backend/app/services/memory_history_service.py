"""
Memory history / audit service.

MemoryHistory (TASK 5) icin append-only, kullanici-izolasyonlu bir
audit-trail API'si (PHASE 1 - TASK 9).

Bu modul:
- update_memory_history() veya delete_memory_history() ICERMEZ - history
  append-only'dir, olusturulduktan sonra degistirilmez (fiziksel silme
  yalnizca Memory parent'i silindiginde DB CASCADE ile olur - bu normal
  audit mutasyonu degil, parent deletion davranisidir, TASK 5 karari).
- Raw SQL icermez, yalnizca SQLAlchemy ORM kullanir.
- Transaction'in sahibi DEGILDIR: yalnizca db.flush() kullanir.
- Lifecycle fonksiyonlarinin (transition_memory_status, supersede_memory)
  URETTIGI history kayitlarini YONETMEZ - o entegrasyon memory_service.py
  icinde, Memory objesi zaten elde bulundugu icin dogrudan yapilir. Bu
  modul, DISARIDAN (orn. ileride bir API katmani veya manuel audit girisi)
  ID-tabanli, ownership-dogrulamali bir history yazma/okuma yolu sunar -
  memory_source_service.py ile ayni desen.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Memory, MemoryHistory
from app.models.memory_lifecycle import (
    InvalidMemoryHistoryEntry,
    MemoryHistoryNotFound,
    validate_changed_at,
    validate_pagination,
)
from app.services.memory_retrieval_service import get_memory_by_id


def create_memory_history(
    db: Session,
    user_id: uuid.UUID,
    memory_id: uuid.UUID,
    field_changed: str,
    old_value: str | None,
    new_value: str | None,
    change_reason: str,
    changed_at: datetime | None = None,
) -> MemoryHistory:
    """
    Bir Memory icin append-only bir audit kaydi olusturur.

    Sirasiyla dogrular:
      1. Memory gercekten var mi ve user_id'ye mi ait (get_memory_by_id
         uzerinden - bulunamazsa/cross-user ise MemoryNotFound)
      2. field_changed bos olamaz
      3. change_reason bos olamaz
      4. changed_at verilmisse timezone-aware olmali

    changed_at verilmezse, MemoryHistory.changed_at kolonundaki
    server_default=func.now() (TASK 5) devreye girer - yani DB
    tarafindan uretilen guncel UTC zaman damgasi kullanilir.

    Session'i COMMIT ETMEZ - yalnizca flush eder.
    """
    memory = get_memory_by_id(db, user_id, memory_id)

    if not field_changed or not field_changed.strip():
        raise InvalidMemoryHistoryEntry("field_changed must not be empty")
    if not change_reason or not change_reason.strip():
        raise InvalidMemoryHistoryEntry("change_reason must not be empty")
    if changed_at is not None:
        validate_changed_at(changed_at)

    kwargs: dict = {}
    if changed_at is not None:
        kwargs["changed_at"] = changed_at

    history = MemoryHistory(
        memory_id=memory.id,
        field_changed=field_changed,
        old_value=old_value,
        new_value=new_value,
        change_reason=change_reason,
        **kwargs,
    )
    db.add(history)
    db.flush()
    return history


def get_memory_history(
    db: Session,
    user_id: uuid.UUID,
    memory_id: uuid.UUID,
    *,
    field_changed: str | None = None,
    change_reason: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[MemoryHistory]:
    """
    Bir Memory'nin audit gecmisini getirir.

    Guvenlik: once get_memory_by_id ile Memory'nin gercekten user_id'ye
    ait oldugu dogrulanir (bulunamazsa/cross-user ise MemoryNotFound).

    Siralama: changed_at DESC, esitlikte id DESC (sabit, kullanici
    tarafindan degistirilemez).
    """
    memory = get_memory_by_id(db, user_id, memory_id)
    validate_pagination(limit, offset)

    conditions = [MemoryHistory.memory_id == memory.id]
    if field_changed is not None:
        conditions.append(MemoryHistory.field_changed == field_changed)
    if change_reason is not None:
        conditions.append(MemoryHistory.change_reason == change_reason)

    stmt = (
        select(MemoryHistory)
        .where(*conditions)
        .order_by(MemoryHistory.changed_at.desc(), MemoryHistory.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.execute(stmt).scalars().all())


def get_memory_history_entry_by_id(
    db: Session, user_id: uuid.UUID, history_id: uuid.UUID
) -> MemoryHistory:
    """
    Tek bir MemoryHistory kaydini, History -> Memory -> User ownership
    zincirini dogrulayarak getirir.

    Bulunamazsa VEYA baska bir kullaniciya aitse AYNI MemoryHistoryNotFound
    exception'i firlatilir - bilgi sizintisi olmaz.
    """
    stmt = (
        select(MemoryHistory)
        .join(Memory, MemoryHistory.memory_id == Memory.id)
        .where(MemoryHistory.id == history_id, Memory.user_id == user_id)
    )
    entry = db.execute(stmt).scalar_one_or_none()
    if entry is None:
        raise MemoryHistoryNotFound(
            f"MemoryHistory {history_id} not found for this user"
        )
    return entry