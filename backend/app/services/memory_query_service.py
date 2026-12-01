"""
Memory query / search service.

Memories tablosu uzerinde kullanici-izolasyonlu, birlestirilebilir
filtrelerle (metin arama, status, type, confidence araligi) veritabani
tabanli arama yapan salt-okunur servis katmani (PHASE 1 - TASK 10,
PHASE 1 - TASK 11'de sozlesme netlestirildi).

Bu modul:
- Semantic/vector search, embedding, harici AI cagrisi ICERMEZ.
- Yalnizca database-backed filtreleme + metin arama yapar.
- Read-only'dir: db.commit(), db.flush(), db.add() cagirmaz - Memory
  kayitlarini hicbir sekilde degistirmez, transaction yonetimi tamamen
  caller'a aittir.
- Mevcut proje mimarisiyle (senkron SQLAlchemy Session) tutarlidir -
  bu projede async SQLAlchemy KULLANILMIYOR; fonksiyon kasitli olarak
  senkron (def, Session) yazilmistir, AsyncSession/async def kullanilmaz.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Memory
from app.models.memory_lifecycle import (
    InvalidMemoryConfidence,
    MemoryStatus,
    validate_confidence,
    validate_memory_status,
    validate_memory_type,
    validate_pagination,
)


def _escape_like_wildcards(value: str) -> str:
    """
    ILIKE icin kullanicidan gelen serbest metindeki '%' ve '_' joker
    karakterlerini kacirir, boylece kullanicinin arama metni yanlislikla
    joker karakter gibi davranmaz. Raw SQL string interpolation ICERMEZ -
    SQLAlchemy'nin parametreli ilike()/escape mekanizmasi kullanilir.

    Kacirma sirasi onemlidir: once ters egik cizgi, sonra '%' ve '_'
    kacirilir - aksi halde kacirma karakterinin kendisi yeniden
    kacirilmis olurdu.
    """
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_memories(
    db: Session,
    user_id: uuid.UUID,
    *,
    query: str | None = None,
    status: MemoryStatus | str | None = None,
    memory_type: str | None = None,
    min_confidence: float | None = None,
    max_confidence: float | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Memory]:
    """
    Bir kullanicinin Memory kayitlarini filtreli/aranabilir sekilde getirir.

    GUVENLIK: sorguya HER ZAMAN Memory.user_id == user_id kosulu eklenir -
    baska kullaniciya ait hicbir Memory, hicbir filtre kombinasyonuyla
    donmez.

    METIN ARAMA: query verilirse (bos/whitespace degilse) Memory.content
    uzerinde case-insensitive ILIKE ile arama yapilir; '%' ve '_' joker
    karakterleri escape edilir. query None veya yalnizca whitespace ise
    metin filtresi HIC UYGULANMAZ (anlamsiz LIKE '%%' kosulu olusturulmaz).

    FILTRELER: status, memory_type, min_confidence, max_confidence - hepsi
    opsiyonel ve birlikte kullanilabilir, hepsi AND ile birlesir.

    VALIDATION (mevcut TASK 6/7 yardimcilariyla, yeni exception yok):
      - status verilmisse gecerli bir Memory.status degeri olmali
        (validate_memory_status)
      - memory_type verilmisse gecerli bir Memory.type degeri olmali
        (validate_memory_type)
      - min_confidence/max_confidence verilmisse [0.0, 1.0] araliginda,
        NaN/infinite olmayan sayisal degerler olmali (validate_confidence)
      - min_confidence > max_confidence ise InvalidMemoryConfidence
        firlatilir
      - limit/offset gecerli araliklarda olmali (validate_pagination:
        1 <= limit <= 100, offset >= 0)

    SIRALAMA: last_observed_at DESC, created_at DESC - deterministic,
    TASK 7/8/9'daki retrieval servisleriyle ayni sabit siralama deseni.
    Kullanici girdisiyle DEGISTIRILEMEZ, serbest ORDER BY kabul edilmez.

    SAYFALAMA: limit/offset veritabani sorgusu seviyesinde (SQL LIMIT/
    OFFSET) uygulanir.

    RETURN: list[Memory] - hic sonuc yoksa hata firlatmaz, bos liste
    ([]) doner. Donus degeri ham SQLAlchemy ORM nesneleridir; bu
    fonksiyon herhangi bir serialization/response schema uygulamaz.

    READ-ONLY: Bu fonksiyon db.commit(), db.flush() veya db.add()
    CAGIRMAZ; Memory kayitlarini hicbir sekilde degistirmez. Transaction
    yonetimi tamamen caller'a aittir.
    """
    validate_pagination(limit, offset)

    if status is not None:
        validate_memory_status(status)
    if memory_type is not None:
        validate_memory_type(memory_type)
    if min_confidence is not None:
        validate_confidence(min_confidence)
    if max_confidence is not None:
        validate_confidence(max_confidence)
    if (
        min_confidence is not None
        and max_confidence is not None
        and min_confidence > max_confidence
    ):
        raise InvalidMemoryConfidence(
            f"min_confidence ({min_confidence}) cannot be greater than "
            f"max_confidence ({max_confidence})"
        )

    conditions = [Memory.user_id == user_id]

    if status is not None:
        conditions.append(Memory.status == status)
    if memory_type is not None:
        conditions.append(Memory.type == memory_type)
    if min_confidence is not None:
        conditions.append(Memory.confidence >= min_confidence)
    if max_confidence is not None:
        conditions.append(Memory.confidence <= max_confidence)

    normalized_query = query.strip() if query is not None else None
    if normalized_query:
        escaped = _escape_like_wildcards(normalized_query)
        conditions.append(Memory.content.ilike(f"%{escaped}%", escape="\\"))

    stmt = (
        select(Memory)
        .where(*conditions)
        .order_by(Memory.last_observed_at.desc(), Memory.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(db.execute(stmt).scalars().all())