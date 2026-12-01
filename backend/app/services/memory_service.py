"""
Memory domain service.

Memory lifecycle islemlerini (olusturma, status gecisi, supersession,
arsivleme) ve provenance (MemorySource) olusturmayi modelden ayiran
service katmani (PHASE 1 - TASK 6). PHASE 1 - TASK 9'dan itibaren
lifecycle mutasyonlari (status gecisi, supersession) ayni transaction
icinde append-only bir MemoryHistory kaydi da olusturur.

Bu modul:
- LLM, extraction, embeddings, retrieval icermez.
- API endpoint degildir.
- Transaction'in sahibi DEGILDIR: yalnizca db.flush() kullanir, db.commit()
  cagirmaz. Commit/rollback sorumlulugu caller'a aittir. Bir Memory
  mutasyonu ile ona eslik eden MemoryHistory kaydi AYNI flush cagrisi
  cevresinde olusturulur; boylece caller rollback yaparsa ikisi birlikte
  geri alinir, commit yaparsa ikisi birlikte kalicilasir.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import Conversation, Memory, MemoryHistory, MemorySource, Message, User
from app.models.memory_lifecycle import (
    InvalidMemoryOwnership,
    InvalidMemorySupersession,
    MemoryStatus,
    validate_confidence,
    validate_memory_source_invariant,
    validate_memory_source_type,
    validate_memory_status,
    validate_memory_type,
    validate_status_transition,
    validate_temporal_range,
)


def create_memory(
    db: Session,
    *,
    user_id: uuid.UUID,
    type: str,
    content: str,
    confidence: float,
    first_observed_at: datetime,
    last_observed_at: datetime,
    status: str = MemoryStatus.CANDIDATE.value,
    structured_data: dict[str, Any] | None = None,
    last_confirmed_at: datetime | None = None,
) -> Memory:
    """
    Yeni bir Memory olusturur. Asagidakileri dogrular:
      - user gercekten var mi
      - type gecerli mi
      - status gecerli mi
      - confidence [0.0, 1.0] araliginda, NaN/infinite degil
      - first_observed_at <= last_observed_at
      - last_confirmed_at verilmisse first_observed_at <= last_confirmed_at
      - tum zaman alanlari timezone-aware

    Session'i COMMIT ETMEZ - yalnizca flush eder, boylece Memory.id
    caller'a doner ama transaction'in sahibi caller'da kalir.

    NOT (PHASE 1 - TASK 9): Bu fonksiyon bir MemoryHistory kaydi
    OLUSTURMAZ - ilk olusturma bir "degisim" degil, bir baslangic
    durumudur. History yalnizca sonraki mutasyonlarda (status gecisi,
    supersession) uretilir.
    """
    user = db.get(User, user_id)
    if user is None:
        raise ValueError(f"User {user_id} does not exist")

    validate_memory_type(type)
    validate_memory_status(status)
    validate_confidence(confidence)
    validate_temporal_range(first_observed_at, last_observed_at, last_confirmed_at)

    memory = Memory(
        user_id=user_id,
        type=type,
        content=content,
        structured_data=structured_data,
        confidence=confidence,
        status=status,
        first_observed_at=first_observed_at,
        last_observed_at=last_observed_at,
        last_confirmed_at=last_confirmed_at,
    )
    db.add(memory)
    db.flush()
    return memory


def transition_memory_status(db: Session, memory: Memory, new_status: str) -> Memory:
    """
    Memory.status degisikligini PHASE 1 - TASK 4/6'da kilitlenen lifecycle
    kurallarina gore uygular:
      1. mevcut status alinir (memory.status)
      2. gecisin gecerliligi kontrol edilir (validate_status_transition)
      3. gecerliyse Memory.status degistirilir
      4. updated_at, mevcut ORM onupdate mekanizmasiyla (TASK 3) otomatik
         guncellenir - burada elle set edilmez
      5. gecersizse InvalidMemoryStatusTransition firlatilir, DB'ye
         hicbir sey yazilmaz (History dahil)

    PHASE 1 - TASK 9: Basarili bir gecis, ayni flush icinde bir
    MemoryHistory kaydi da uretir:
      field_changed = "status"
      old_value = eski status
      new_value = yeni status
      change_reason = "status_transition"

    Session'i COMMIT ETMEZ - yalnizca flush eder.
    """
    old_status = memory.status
    validate_status_transition(old_status, new_status)

    memory.status = new_status

    history_entry = MemoryHistory(
        memory_id=memory.id,
        field_changed="status",
        old_value=old_status,
        new_value=new_status,
        change_reason="status_transition",
    )
    db.add(history_entry)

    db.flush()
    return memory


def supersede_memory(db: Session, old_memory: Memory, new_memory: Memory) -> Memory:
    """
    old_memory'i new_memory ile supersede eder. Sirasiyla dogrular:
      1. old_memory ve new_memory ayni Memory olamaz (self-supersession)
      2. old_memory.user_id == new_memory.user_id olmali (cross-user
         izolasyonu - guvenlik kurali)
      3. new_memory aktif olmali (SUPERSEDED veya ARCHIVED olamaz)
      4. old_memory yalnizca lifecycle'in izin verdigi bir status'ten
         SUPERSEDED'e gecebilir (CONFIRMED veya CONFLICTED'ten)

    Basariliysa:
      - old_memory.status = SUPERSEDED
      - old_memory.superseded_by_id = new_memory.id

    PHASE 1 - TASK 9: Basarili bir supersession, ayni flush icinde IKI
    MemoryHistory kaydi uretir - status ve superseded_by_id iki AYRI
    alan oldugu icin (bilgi kaybi olmadan) iki ayri satir:
      1) field_changed="status", old_value=eski status,
         new_value="SUPERSEDED", change_reason="superseded"
      2) field_changed="superseded_by_id", old_value=None,
         new_value=str(new_memory.id), change_reason="superseded"

    Basarisiz denemelerde (self-supersession, cross-user, pasif
    new_memory, gecersiz transition) HICBIR history kaydi uretilmez -
    exception ilk kontrolde firlatilir.

    Session'i COMMIT ETMEZ - yalnizca flush eder.
    """
    if old_memory.id == new_memory.id:
        raise InvalidMemorySupersession("A Memory cannot supersede itself")

    if old_memory.user_id != new_memory.user_id:
        raise InvalidMemoryOwnership(
            "Cannot supersede a Memory with a Memory belonging to a different user"
        )

    if new_memory.status in (MemoryStatus.SUPERSEDED.value, MemoryStatus.ARCHIVED.value):
        raise InvalidMemorySupersession(
            f"new_memory must be active to supersede with it, got status={new_memory.status!r}"
        )

    old_status = old_memory.status
    validate_status_transition(old_status, MemoryStatus.SUPERSEDED.value)

    old_memory.status = MemoryStatus.SUPERSEDED.value
    old_memory.superseded_by_id = new_memory.id

    status_history_entry = MemoryHistory(
        memory_id=old_memory.id,
        field_changed="status",
        old_value=old_status,
        new_value=MemoryStatus.SUPERSEDED.value,
        change_reason="superseded",
    )
    superseded_by_history_entry = MemoryHistory(
        memory_id=old_memory.id,
        field_changed="superseded_by_id",
        old_value=None,
        new_value=str(new_memory.id),
        change_reason="superseded",
    )
    db.add(status_history_entry)
    db.add(superseded_by_history_entry)

    db.flush()
    return old_memory


def archive_memory(db: Session, memory: Memory) -> Memory:
    """
    Memory.status -> ARCHIVED.

    ARCHIVED zaten terminal bir durum oldugu icin (VALID_STATUS_TRANSITIONS
    icinde ARCHIVED'in hedef kumesi bos), zaten ARCHIVED olan bir Memory'i
    tekrar arsivlemeye calismak InvalidMemoryStatusTransition firlatir.
    Bu IDEMPOTENT BASARI DEGILDIR - bilincli bir tasarim karari (PHASE 1 -
    TASK 6, bolum 10): ARCHIVED -> ARCHIVED, lifecycle tablosunda tanimli
    bir gecis degildir.

    PHASE 1 - TASK 9: Bu fonksiyon transition_memory_status'u cagirdigi
    icin history uretimi otomatik olarak miras alinir (change_reason=
    "status_transition") - ayrica kod tekrari gerekmez.
    """
    return transition_memory_status(db, memory, MemoryStatus.ARCHIVED.value)


def create_memory_source(
    db: Session,
    *,
    memory: Memory,
    source_type: str,
    extraction_confidence: float,
    observed_at: datetime,
    message: Message | None = None,
    conversation: Conversation | None = None,
) -> MemorySource:
    """
    Bir Memory'e provenance (MemorySource) ekler. Dogrular:
      - source_type gecerli bir deger mi
      - extraction_confidence [0.0, 1.0] araliginda mi
      - source_type == "message" ise message verilmis mi (invariant)
      - CROSS-USER PROVENANCE ENGELLENIR: message verilmisse,
        message.conversation.user_id == memory.user_id olmali;
        conversation dogrudan verilmisse, conversation.user_id ==
        memory.user_id olmali

    Session'i COMMIT ETMEZ - yalnizca flush eder.
    """
    validate_memory_source_type(source_type)
    validate_confidence(extraction_confidence)
    validate_memory_source_invariant(source_type, message.id if message else None)

    resolved_conversation_id: uuid.UUID | None = None

    if message is not None:
        owning_conversation = message.conversation
        if owning_conversation is None or owning_conversation.user_id != memory.user_id:
            raise InvalidMemoryOwnership(
                "MemorySource message does not belong to the same user as the Memory"
            )
        if conversation is not None and conversation.id != owning_conversation.id:
            raise InvalidMemoryOwnership(
                "MemorySource conversation does not match the message's conversation"
            )
        resolved_conversation_id = owning_conversation.id
    elif conversation is not None:
        if conversation.user_id != memory.user_id:
            raise InvalidMemoryOwnership(
                "MemorySource conversation does not belong to the same user as the Memory"
            )
        resolved_conversation_id = conversation.id

    source = MemorySource(
        memory_id=memory.id,
        source_type=source_type,
        message_id=message.id if message else None,
        conversation_id=resolved_conversation_id,
        extraction_confidence=extraction_confidence,
        observed_at=observed_at,
    )
    db.add(source)
    db.flush()
    return source