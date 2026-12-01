"""
Memory source / provenance service.

Memory ile onu destekleyen ham kaynaklar (Message, Conversation, manuel
girisler) arasindaki provenance iliskisini ID-tabanli, kullanici-izolasyonlu
bir API uzerinden yoneten servis katmani (PHASE 1 - TASK 8).

Bu modul:
- TASK 5'teki MemorySource modelini ve TASK 6/7'deki validation/exception
  altyapisini yeniden kullanir; paralel bir validation sistemi kurmaz.
- Raw SQL icermez, yalnizca SQLAlchemy ORM kullanir.
- Transaction'in sahibi DEGILDIR: yalnizca db.flush() kullanir, db.commit()
  cagirmaz - mevcut service mimarisiyle (memory_service.py) tutarli.
- memory_service.py'deki nesne-tabanli create_memory_source fonksiyonuna
  DOKUNMAZ; bu, ID-tabanli, ayri bir cagri sozlesmesidir.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Conversation, Memory, MemorySource, Message
from app.models.memory_lifecycle import (
    InvalidMemoryOwnership,
    MemorySourceNotFound,
    validate_confidence,
    validate_memory_source_invariant,
    validate_memory_source_type,
    validate_observed_at,
    validate_pagination,
)
from app.services.memory_retrieval_service import get_memory_by_id


def create_memory_source(
    db: Session,
    user_id: uuid.UUID,
    memory_id: uuid.UUID,
    source_type: str,
    extraction_confidence: float,
    observed_at: datetime,
    message_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
) -> MemorySource:
    """
    Bir Memory'e provenance (MemorySource) ekler.

    Sirasiyla dogrular:
      1. Memory gercekten var mi ve user_id'ye mi ait (get_memory_by_id
         uzerinden - bulunamazsa/cross-user ise MemoryNotFound)
      2. source_type gecerli mi
      3. extraction_confidence [0.0, 1.0] araliginda mi
      4. observed_at timezone-aware mi
      5. source_type == "message" ise message_id verilmis mi (invariant)
      6. message_id verilmisse: message var mi, conversation'i var mi,
         conversation.user_id == user_id mi, conversation.user_id ==
         memory.user_id mi (hepsi InvalidMemoryOwnership ile reddedilir,
         bulunamama ile cross-user ayni sekilde ele alinir)
      7. conversation_id verilmisse: conversation var mi, user_id'ye ait
         mi (aynen InvalidMemoryOwnership)
      8. message_id VE conversation_id birlikte verilmisse, ikisinin
         ayni conversation'a ait oldugu dogrulanir

    DUPLICATE DAVRANISI (PHASE 1 - TASK 8, bolum 9 karari):
    Eger (memory_id, source_type, message_id, conversation_id) dortlusuyle
    ayni bir MemorySource zaten varsa, YENI SATIR OLUSTURULMAZ - mevcut
    kayit oldugu gibi geri dondurulur (idempotent). Gerekce: ayni ham
    kaynaktan ayni Memory icin tekrar extraction yapilmasi (orn. pipeline
    tekrar calistirilirsa), provenance gurultusu yaratmadan guvenle
    tekrar cagrilabilir olmalidir.

    Session'i COMMIT ETMEZ - yalnizca flush eder.
    """
    memory = get_memory_by_id(db, user_id, memory_id)

    validate_memory_source_type(source_type)
    validate_confidence(extraction_confidence)
    validate_observed_at(observed_at)
    validate_memory_source_invariant(source_type, message_id)

    resolved_message: Message | None = None
    resolved_conversation: Conversation | None = None

    if message_id is not None:
        resolved_message = db.get(Message, message_id)
        if resolved_message is None:
            raise InvalidMemoryOwnership(
                "Referenced message does not exist or is not accessible"
            )
        owning_conversation = resolved_message.conversation
        if owning_conversation is None or owning_conversation.user_id != user_id:
            raise InvalidMemoryOwnership(
                "Referenced message does not belong to this user"
            )
        if owning_conversation.user_id != memory.user_id:
            raise InvalidMemoryOwnership(
                "Referenced message does not belong to the same user as the Memory"
            )
        resolved_conversation = owning_conversation

    if conversation_id is not None:
        explicit_conversation = db.get(Conversation, conversation_id)
        if explicit_conversation is None:
            raise InvalidMemoryOwnership(
                "Referenced conversation does not exist or is not accessible"
            )
        if explicit_conversation.user_id != user_id:
            raise InvalidMemoryOwnership(
                "Referenced conversation does not belong to this user"
            )
        if (
            resolved_conversation is not None
            and explicit_conversation.id != resolved_conversation.id
        ):
            raise InvalidMemoryOwnership(
                "conversation_id does not match the message's conversation"
            )
        resolved_conversation = explicit_conversation

    resolved_message_id = resolved_message.id if resolved_message else None
    resolved_conversation_id = (
        resolved_conversation.id if resolved_conversation else None
    )

    existing = db.execute(
        select(MemorySource).where(
            MemorySource.memory_id == memory.id,
            MemorySource.source_type == source_type,
            MemorySource.message_id == resolved_message_id,
            MemorySource.conversation_id == resolved_conversation_id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    source = MemorySource(
        memory_id=memory.id,
        source_type=source_type,
        message_id=resolved_message_id,
        conversation_id=resolved_conversation_id,
        extraction_confidence=extraction_confidence,
        observed_at=observed_at,
    )
    db.add(source)
    db.flush()
    return source


def get_memory_sources(
    db: Session,
    user_id: uuid.UUID,
    memory_id: uuid.UUID,
    *,
    source_type: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[MemorySource]:
    """
    Bir Memory'nin provenance kayitlarini getirir.

    Guvenlik: once get_memory_by_id ile Memory'nin gercekten user_id'ye
    ait oldugu dogrulanir (bulunamazsa/cross-user ise MemoryNotFound).

    Siralama: observed_at DESC, esitlikte created_at DESC (sabit).
    """
    memory = get_memory_by_id(db, user_id, memory_id)
    if source_type is not None:
        validate_memory_source_type(source_type)
    validate_pagination(limit, offset)

    conditions = [MemorySource.memory_id == memory.id]
    if source_type is not None:
        conditions.append(MemorySource.source_type == source_type)

    stmt = (
        select(MemorySource)
        .where(*conditions)
        .order_by(MemorySource.observed_at.desc(), MemorySource.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.execute(stmt).scalars().all())


def get_memory_source_by_id(
    db: Session, user_id: uuid.UUID, source_id: uuid.UUID
) -> MemorySource:
    """
    Tek bir MemorySource kaydini, Source -> Memory -> User ownership
    zincirini dogrulayarak getirir.

    Bulunamazsa VEYA baska bir kullaniciya aitse AYNI MemorySourceNotFound
    exception'i firlatilir - bilgi sizintisi olmaz.
    """
    stmt = (
        select(MemorySource)
        .join(Memory, MemorySource.memory_id == Memory.id)
        .where(MemorySource.id == source_id, Memory.user_id == user_id)
    )
    source = db.execute(stmt).scalar_one_or_none()
    if source is None:
        raise MemorySourceNotFound(f"MemorySource {source_id} not found for this user")
    return source


def list_memory_sources_for_message(
    db: Session,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> list[MemorySource]:
    """
    "Bu mesaj hangi Memory'lere kaynak olmus?" sorusunu cevaplar.

    Guvenlik: Message'in conversation'i uzerinden user ownership
    dogrulanir; bulunamazsa/cross-user ise InvalidMemoryOwnership.
    Ayrica donen her source'un bagli oldugu Memory'nin de ayni user'a
    ait oldugu sorguya (Memory.user_id == user_id join kosulu) dahil
    edilir - defense-in-depth.

    Siralama: observed_at DESC, esitlikte created_at DESC (sabit).
    """
    message = db.get(Message, message_id)
    if message is None or message.conversation is None or message.conversation.user_id != user_id:
        raise InvalidMemoryOwnership(
            "Referenced message does not exist or is not accessible"
        )
    validate_pagination(limit, offset)

    stmt = (
        select(MemorySource)
        .join(Memory, MemorySource.memory_id == Memory.id)
        .where(MemorySource.message_id == message_id, Memory.user_id == user_id)
        .order_by(MemorySource.observed_at.desc(), MemorySource.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.execute(stmt).scalars().all())


def list_memory_sources_for_conversation(
    db: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> list[MemorySource]:
    """
    "Bu conversation'dan hangi Memory kaynaklari olusturulmus?" sorusunu
    cevaplar.

    Guvenlik: Conversation ownership dogrulanir; bulunamazsa/cross-user
    ise InvalidMemoryOwnership. Donen her source'un bagli oldugu Memory'nin
    de ayni user'a ait oldugu join kosuluna dahildir.

    Siralama: observed_at DESC, esitlikte created_at DESC (sabit).
    """
    conversation = db.get(Conversation, conversation_id)
    if conversation is None or conversation.user_id != user_id:
        raise InvalidMemoryOwnership(
            "Referenced conversation does not exist or is not accessible"
        )
    validate_pagination(limit, offset)

    stmt = (
        select(MemorySource)
        .join(Memory, MemorySource.memory_id == Memory.id)
        .where(
            MemorySource.conversation_id == conversation_id,
            Memory.user_id == user_id,
        )
        .order_by(MemorySource.observed_at.desc(), MemorySource.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.execute(stmt).scalars().all())