"""
Memory domain validation + lifecycle.

Bu modul bir veritabani modeli DEGILDIR. Memory/MemorySource/MemoryHistory/
ConflictGroup alanlarinin gecerli degerlerini, Memory.status lifecycle
gecislerini ve temel domain kurallarini (confidence, temporal tutarlilik,
source invariant, pagination) tanimlayan, service layer tarafindan
kullanilan saf Python yardimci yapisidir (PHASE 1 - TASK 4/5/6/7/8/9
tasarim kararlarina dayanir).

Otomatik status gecisi tetikleyen herhangi bir servis/pipeline mantigi
bu modulun kapsami disindadir - bu modul yalnizca "gecerli mi?" sorusunu
cevaplar, "ne zaman gecis yapilmali?" sorusunu cevaplamaz.
"""

from __future__ import annotations

import math
from datetime import datetime
from enum import Enum


# --------------------------------------------------------------------------
# EXCEPTIONS
# --------------------------------------------------------------------------


class MemoryDomainError(Exception):
    """Tum Memory domain/lifecycle validation hatalari icin ortak taban."""


class InvalidMemoryType(MemoryDomainError):
    """Memory.type gecersiz bir deger icerdiginde firlatilir."""


class InvalidMemoryStatusTransition(MemoryDomainError):
    """
    Memory.status icin gecersiz bir deger veya gecersiz bir lifecycle
    gecisi denendiginde firlatilir.
    """


class InvalidMemoryConfidence(MemoryDomainError):
    """confidence / extraction_confidence 0.0-1.0 araliginin disinda,
    NaN, infinite veya sayisal olmayan bir deger oldugunda firlatilir."""


class InvalidMemoryTemporalRange(MemoryDomainError):
    """Memory'nin zaman alanlari (first/last_observed_at, last_confirmed_at,
    MemorySource.observed_at, MemoryHistory.changed_at) tutarsiz veya
    timezone-naive oldugunda firlatilir."""


class InvalidMemoryOwnership(MemoryDomainError):
    """
    Cross-user bir islem (provenance veya supersession) denendiginde
    firlatilir.

    PHASE 1 - TASK 8'den itibaren bu exception ayrica su durumda da
    kullanilir: bir MemorySource olusturulurken veya bir Message/
    Conversation uzerinden source listelenirken referans verilen
    Message/Conversation ya HIC YOKSA ya da BASKA BIR KULLANICIYA
    aitse - ikisi de AYNI exception ile temsil edilir, boylece
    "boyle bir kayit var ama sana ait degil" ile "boyle bir kayit
    hic yok" arasinda bilgi sizintisi olusmaz.
    """


class InvalidMemorySource(MemoryDomainError):
    """MemorySource.source_type gecersiz oldugunda veya
    source_type == 'message' invariant'i ihlal edildiginde firlatilir."""


class InvalidMemorySupersession(MemoryDomainError):
    """Gecersiz bir supersession denendiginde (self-supersession, pasif
    bir Memory ile supersede etmeye calismak vb.) firlatilir."""


class InvalidConflictGroupStatus(MemoryDomainError):
    """ConflictGroup.status gecersiz bir deger icerdiginde firlatilir."""


class MemoryNotFound(MemoryDomainError):
    """
    Istenen Memory bulunamadiginda VEYA baska bir kullaniciya ait
    oldugunda firlatilir (PHASE 1 - TASK 7).

    Bilincli olarak "bulunamadi" ile "baska kullaniciya ait" durumlari
    AYNI exception ile temsil edilir - aksi halde cross-user bir
    memory_id denemesi, o Memory'nin var oldugunu (sadece erisim
    reddedildigini) aciga cikarir. Bu bir bilgi sizintisi olurdu.
    """


class MemorySourceNotFound(MemoryDomainError):
    """
    Istenen MemorySource bulunamadiginda VEYA (Source -> Memory -> User
    zinciri uzerinden) baska bir kullaniciya ait oldugunda firlatilir
    (PHASE 1 - TASK 8). MemoryNotFound'un source-ozel karsiligi, ayni
    bilgi-sizintisi-onleme prensibiyle.
    """


class MemoryHistoryNotFound(MemoryDomainError):
    """
    Istenen MemoryHistory kaydi bulunamadiginda VEYA (History -> Memory ->
    User zinciri uzerinden) baska bir kullaniciya ait oldugunda firlatilir
    (PHASE 1 - TASK 9). MemoryNotFound/MemorySourceNotFound ile ayni
    bilgi-sizintisi-onleme prensibiyle.
    """


class InvalidMemoryHistoryEntry(MemoryDomainError):
    """
    MemoryHistory kaydi olusturulurken field_changed veya change_reason
    bos oldugunda firlatilir (PHASE 1 - TASK 9).
    """


class InvalidMemoryPagination(MemoryDomainError):
    """limit/offset gecerli aralik disinda oldugunda firlatilir
    (PHASE 1 - TASK 7)."""


# --------------------------------------------------------------------------
# ENUMS  (ornek kullanim: MemoryType.FACT, MemoryStatus.CONFIRMED)
# --------------------------------------------------------------------------


class MemoryType(str, Enum):
    FACT = "FACT"
    PREFERENCE = "PREFERENCE"
    SKILL = "SKILL"
    PROJECT = "PROJECT"
    GOAL = "GOAL"
    RELATIONSHIP = "RELATIONSHIP"
    CONTEXT = "CONTEXT"
    EVENT = "EVENT"
    CONSTRAINT = "CONSTRAINT"


class MemoryStatus(str, Enum):
    CANDIDATE = "CANDIDATE"
    CONFIRMED = "CONFIRMED"
    UNCERTAIN = "UNCERTAIN"
    SUPERSEDED = "SUPERSEDED"
    CONFLICTED = "CONFLICTED"
    ARCHIVED = "ARCHIVED"


class MemorySourceType(str, Enum):
    MESSAGE = "message"
    MANUAL_INPUT = "manual_input"
    DERIVED = "derived"


class ConflictGroupStatus(str, Enum):
    UNRESOLVED = "UNRESOLVED"
    RESOLVED_BY_USER = "RESOLVED_BY_USER"
    RESOLVED_AUTOMATICALLY = "RESOLVED_AUTOMATICALLY"
    DISMISSED = "DISMISSED"


# Application-level gecerli deger kumeleri (PostgreSQL ENUM DEGIL).
MEMORY_TYPES: frozenset[str] = frozenset(item.value for item in MemoryType)
MEMORY_STATUSES: frozenset[str] = frozenset(item.value for item in MemoryStatus)
MEMORY_SOURCE_TYPES: frozenset[str] = frozenset(
    item.value for item in MemorySourceType
)
CONFLICT_GROUP_STATUSES: frozenset[str] = frozenset(
    item.value for item in ConflictGroupStatus
)

# "Aktif" kabul edilen Memory status'leri (PHASE 1 - TASK 7).
# SUPERSEDED ve ARCHIVED bilincli olarak disarida - bunlar artik
# kullanicinin guncel baglaminin parcasi degil.
ACTIVE_MEMORY_STATUSES: frozenset[str] = frozenset(
    {
        MemoryStatus.CANDIDATE.value,
        MemoryStatus.CONFIRMED.value,
        MemoryStatus.UNCERTAIN.value,
        MemoryStatus.CONFLICTED.value,
    }
)


# --------------------------------------------------------------------------
# STATUS TRANSITION MACHINE  (PHASE 1 - TASK 4/6'da kilitlendi)
# --------------------------------------------------------------------------

VALID_STATUS_TRANSITIONS: dict[str, frozenset[str]] = {
    MemoryStatus.CANDIDATE.value: frozenset(
        {
            MemoryStatus.CONFIRMED.value,
            MemoryStatus.UNCERTAIN.value,
            MemoryStatus.ARCHIVED.value,
        }
    ),
    MemoryStatus.CONFIRMED.value: frozenset(
        {
            MemoryStatus.SUPERSEDED.value,
            MemoryStatus.CONFLICTED.value,
            MemoryStatus.ARCHIVED.value,
        }
    ),
    MemoryStatus.UNCERTAIN.value: frozenset(
        {MemoryStatus.CONFIRMED.value, MemoryStatus.CONFLICTED.value}
    ),
    MemoryStatus.CONFLICTED.value: frozenset(
        {MemoryStatus.CONFIRMED.value, MemoryStatus.SUPERSEDED.value}
    ),
    MemoryStatus.SUPERSEDED.value: frozenset(),
    MemoryStatus.ARCHIVED.value: frozenset(),
}

# Ozellikle yasaklanan gecisler (dokumantasyon ve test amacli - yukaridaki
# tabloda zaten yer almiyorlar, burada acikca isaretleniyor).
EXPLICITLY_FORBIDDEN_TRANSITIONS: frozenset[tuple[str, str]] = frozenset(
    {
        (MemoryStatus.SUPERSEDED.value, MemoryStatus.CONFIRMED.value),
        (MemoryStatus.ARCHIVED.value, MemoryStatus.CONFLICTED.value),
    }
)


def is_valid_status_transition(current_status: str, new_status: str) -> bool:
    """
    current_status -> new_status gecisinin lifecycle'a gore gecerli olup
    olmadigini dondurur. Herhangi bir DB islemi yapmaz, exception firlatmaz.
    """
    if current_status not in VALID_STATUS_TRANSITIONS:
        return False
    return new_status in VALID_STATUS_TRANSITIONS[current_status]


def validate_status_transition(current_status: str, new_status: str) -> None:
    """
    is_valid_status_transition'in exception-firlatan hali. Service layer
    tarafindan status degistirilmeden once cagirilmasi beklenir.
    """
    if not is_valid_status_transition(current_status, new_status):
        raise InvalidMemoryStatusTransition(
            f"Invalid Memory status transition: {current_status!r} -> {new_status!r}"
        )


# --------------------------------------------------------------------------
# MEMBERSHIP VALIDATION (type / status / source_type / conflict status)
# --------------------------------------------------------------------------


def validate_memory_type(value: str) -> None:
    if value not in MEMORY_TYPES:
        raise InvalidMemoryType(f"Invalid Memory type: {value!r}")


def validate_memory_status(value: str) -> None:
    """Bir status degerinin lifecycle'da taninan bir deger olup olmadigini
    dogrular (bir GECIS degil, tek basina degerin gecerliligini kontrol
    eder - orn. Memory olustururken veya status filtresi verilirken
    kullanilir)."""
    if value not in MEMORY_STATUSES:
        raise InvalidMemoryStatusTransition(f"Invalid Memory status value: {value!r}")


def validate_memory_source_type(value: str) -> None:
    if value not in MEMORY_SOURCE_TYPES:
        raise InvalidMemorySource(f"Invalid MemorySource.source_type: {value!r}")


def validate_conflict_group_status(value: str) -> None:
    if value not in CONFLICT_GROUP_STATUSES:
        raise InvalidConflictGroupStatus(f"Invalid ConflictGroup.status: {value!r}")


# --------------------------------------------------------------------------
# CONFIDENCE VALIDATION (Memory.confidence ve MemorySource.extraction_confidence
# icin ayni mantik kullanilir)
# --------------------------------------------------------------------------


def validate_confidence(value: float) -> None:
    """
    0.0 <= value <= 1.0 dogrular. None, NaN, infinity veya sayisal olmayan
    degerleri reddeder. Database CHECK constraint'i zaten var (TASK 5) -
    bu fonksiyon ayni kurali application-level'de de zorlar, DB'ye
    guvenip atlamaz.
    """
    if value is None:
        raise InvalidMemoryConfidence("confidence is required")
    try:
        numeric_value = float(value)
    except (TypeError, ValueError):
        raise InvalidMemoryConfidence(
            f"confidence must be numeric, got {value!r}"
        ) from None
    if math.isnan(numeric_value):
        raise InvalidMemoryConfidence("confidence cannot be NaN")
    if math.isinf(numeric_value):
        raise InvalidMemoryConfidence("confidence cannot be infinite")
    if not (0.0 <= numeric_value <= 1.0):
        raise InvalidMemoryConfidence(
            f"confidence must be between 0.0 and 1.0, got {numeric_value}"
        )


# --------------------------------------------------------------------------
# TEMPORAL VALIDATION
# --------------------------------------------------------------------------


def _ensure_timezone_aware(value: datetime, field_name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise InvalidMemoryTemporalRange(f"{field_name} must be timezone-aware")


def validate_temporal_range(
    first_observed_at: datetime,
    last_observed_at: datetime,
    last_confirmed_at: datetime | None = None,
) -> None:
    """
    first_observed_at <= last_observed_at dogrular.
    last_confirmed_at verilmisse first_observed_at <= last_confirmed_at
    dogrular.

    last_confirmed_at <= last_observed_at KASITLI OLARAK zorlanmiyor -
    bir bilginin dogrulanma zamani ile en son gozlemlenme zamani farkli
    temporal anlamlara sahip olabilir (PHASE 1 - TASK 6, bolum 16).

    Tum degerler timezone-aware olmali; naive datetime sessizce kabul
    edilmez.
    """
    _ensure_timezone_aware(first_observed_at, "first_observed_at")
    _ensure_timezone_aware(last_observed_at, "last_observed_at")
    if last_confirmed_at is not None:
        _ensure_timezone_aware(last_confirmed_at, "last_confirmed_at")

    if first_observed_at > last_observed_at:
        raise InvalidMemoryTemporalRange(
            "first_observed_at cannot be after last_observed_at"
        )

    if last_confirmed_at is not None and first_observed_at > last_confirmed_at:
        raise InvalidMemoryTemporalRange(
            "first_observed_at cannot be after last_confirmed_at"
        )


def validate_observed_at(observed_at: datetime) -> None:
    """
    Tek bir datetime'in (orn. MemorySource.observed_at) timezone-aware
    oldugunu dogrular (PHASE 1 - TASK 8). validate_temporal_range'deki
    ayni kontrolu (_ensure_timezone_aware) tek-deger senaryosu icin
    yeniden kullanir.
    """
    _ensure_timezone_aware(observed_at, "observed_at")


def validate_changed_at(changed_at: datetime) -> None:
    """
    MemoryHistory.changed_at icin tek bir datetime'in timezone-aware
    oldugunu dogrular (PHASE 1 - TASK 9). Ayni _ensure_timezone_aware
    yardimcisini yeniden kullanir - validate_observed_at ile ayni desen.
    """
    _ensure_timezone_aware(changed_at, "changed_at")


# --------------------------------------------------------------------------
# MEMORY SOURCE INVARIANT (PHASE 1 - TASK 5, bolum 5)
# --------------------------------------------------------------------------


def validate_memory_source_invariant(source_type: str, message_id) -> None:
    """
    source_type == "message" ise message_id NULL olamaz.
    source_type != "message" ise message_id serbesttir.
    """
    if source_type == MemorySourceType.MESSAGE.value and message_id is None:
        raise InvalidMemorySource(
            "MemorySource.source_type == 'message' requires message_id to be set"
        )


# --------------------------------------------------------------------------
# PAGINATION VALIDATION (PHASE 1 - TASK 7)
# --------------------------------------------------------------------------

MAX_PAGE_SIZE = 100


def validate_pagination(limit: int, offset: int) -> None:
    """
    1 <= limit <= 100 ve offset >= 0 dogrular. Retrieval service
    fonksiyonlari tarafindan cagirilir.
    """
    if limit is None or offset is None:
        raise InvalidMemoryPagination("limit and offset are required")
    if limit < 1:
        raise InvalidMemoryPagination(f"limit must be >= 1, got {limit}")
    if limit > MAX_PAGE_SIZE:
        raise InvalidMemoryPagination(
            f"limit must be <= {MAX_PAGE_SIZE}, got {limit}"
        )
    if offset < 0:
        raise InvalidMemoryPagination(f"offset must be >= 0, got {offset}")