import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.core.database import SessionLocal
from app.models import ConflictGroupMember, Memory, MemoryHistory, MemorySource, User
from app.models.memory_lifecycle import (
    InvalidMemoryConfidence,
    InvalidMemoryPagination,
    InvalidMemoryStatusTransition,
    InvalidMemoryType,
    MemoryStatus,
)
from app.services.memory_query_service import search_memories
from app.services.memory_service import create_memory


def _make_user(db) -> User:
    unique_suffix = uuid.uuid4().hex[:8]
    user = User(
        email=f"query_test_{unique_suffix}@axiomcortex.test",
        display_name="Query Test User",
    )
    db.add(user)
    db.flush()
    return user


def _make_memory(
    db,
    user: User,
    *,
    content: str = "default memory content",
    type: str = "SKILL",
    status: str = MemoryStatus.CONFIRMED.value,
    confidence: float = 0.5,
    last_observed_at: datetime | None = None,
) -> Memory:
    now = last_observed_at or datetime.now(timezone.utc)
    return create_memory(
        db,
        user_id=user.id,
        type=type,
        content=content,
        confidence=confidence,
        first_observed_at=now,
        last_observed_at=now,
        status=status,
    )


def _cleanup(db, *users: User, memories: list[Memory] | None = None):
    memories = memories or []
    for mem in memories:
        db.query(MemoryHistory).filter(MemoryHistory.memory_id == mem.id).delete()
        db.query(MemorySource).filter(MemorySource.memory_id == mem.id).delete()
        db.query(ConflictGroupMember).filter(
            ConflictGroupMember.memory_id == mem.id
        ).delete()
    for mem in memories:
        db.query(Memory).filter(Memory.id == mem.id).update(
            {"superseded_by_id": None}
        )
    db.flush()
    for mem in memories:
        db.query(Memory).filter(Memory.id == mem.id).delete()
    for user in users:
        db.query(User).filter(User.id == user.id).delete()
    db.commit()


# --------------------------------------------------------------------------
# USER ISOLATION
# --------------------------------------------------------------------------


def test_user_isolation_only_own_memories_returned():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_a = None
    memory_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_a = _make_memory(db, user_a, content="user a memory")
        memory_b = _make_memory(db, user_b, content="user b memory")
        db.commit()

        results = search_memories(db, user_a.id)
        result_ids = {m.id for m in results}

        assert memory_a.id in result_ids
        assert memory_b.id not in result_ids
    finally:
        _cleanup(db, user_a, memories=[memory_a] if memory_a else [])
        _cleanup(db, user_b, memories=[memory_b] if memory_b else [])
        db.close()


# --------------------------------------------------------------------------
# FILTRESIZ LISTELEME
# --------------------------------------------------------------------------


def test_unfiltered_listing_returns_all_own_memories():
    db = SessionLocal()
    user = None
    memories = []
    try:
        user = _make_user(db)
        memories.append(_make_memory(db, user, content="first"))
        memories.append(_make_memory(db, user, content="second"))
        db.commit()

        results = search_memories(db, user.id)
        assert len(results) == 2
    finally:
        _cleanup(db, user, memories=memories)
        db.close()


# --------------------------------------------------------------------------
# METIN ARAMA
# --------------------------------------------------------------------------


def test_case_insensitive_text_search():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, content="Kullanici Unreal Engine ogreniyor")
        db.commit()

        results = search_memories(db, user.id, query="unreal engine")
        assert any(m.id == memory.id for m in results)

        results_upper = search_memories(db, user.id, query="UNREAL")
        assert any(m.id == memory.id for m in results_upper)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_text_search_excludes_non_matching_content():
    db = SessionLocal()
    user = None
    memory_match = None
    memory_no_match = None
    try:
        user = _make_user(db)
        memory_match = _make_memory(db, user, content="Python ogreniyor")
        memory_no_match = _make_memory(db, user, content="Basketbol oynuyor")
        db.commit()

        results = search_memories(db, user.id, query="python")
        result_ids = {m.id for m in results}
        assert memory_match.id in result_ids
        assert memory_no_match.id not in result_ids
    finally:
        _cleanup(
            db,
            user,
            memories=[m for m in (memory_match, memory_no_match) if m],
        )
        db.close()


def test_percent_wildcard_is_escaped():
    """
    Icerikte gercekten '%' karakteri gecen bir Memory'nin, '%' arama
    teriminde literal karakter olarak aranip her seyle eslesen bir
    joker karakter gibi davranmadigini dogrular.
    """
    db = SessionLocal()
    user = None
    memory_with_percent = None
    memory_other = None
    try:
        user = _make_user(db)
        memory_with_percent = _make_memory(
            db, user, content="Basari orani %50 arttı"
        )
        memory_other = _make_memory(db, user, content="alakasiz icerik")
        db.commit()

        results = search_memories(db, user.id, query="%50")
        result_ids = {m.id for m in results}

        assert memory_with_percent.id in result_ids
        assert memory_other.id not in result_ids
    finally:
        _cleanup(
            db,
            user,
            memories=[m for m in (memory_with_percent, memory_other) if m],
        )
        db.close()


def test_underscore_wildcard_is_escaped():
    """
    Icerikte gercekten '_' karakteri gecen bir Memory'nin, '_' arama
    teriminde literal karakter olarak aranip herhangi bir tek karakterle
    eslesen bir joker karakter gibi davranmadigini dogrular.
    """
    db = SessionLocal()
    user = None
    memory_with_underscore = None
    memory_other = None
    try:
        user = _make_user(db)
        memory_with_underscore = _make_memory(
            db, user, content="dosya_adi.py uzerinde calisiyor"
        )
        memory_other = _make_memory(db, user, content="dosyaXadi tamamen farkli")
        db.commit()

        results = search_memories(db, user.id, query="dosya_adi")
        result_ids = {m.id for m in results}

        assert memory_with_underscore.id in result_ids
        assert memory_other.id not in result_ids
    finally:
        _cleanup(
            db,
            user,
            memories=[m for m in (memory_with_underscore, memory_other) if m],
        )
        db.close()


def test_none_query_returns_unfiltered_results():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, content="anything here")
        db.commit()

        results = search_memories(db, user.id, query=None)
        assert any(m.id == memory.id for m in results)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_whitespace_only_query_is_ignored():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, content="anything here")
        db.commit()

        results_none = search_memories(db, user.id, query=None)
        results_whitespace = search_memories(db, user.id, query="   ")

        assert {m.id for m in results_none} == {m.id for m in results_whitespace}
        assert any(m.id == memory.id for m in results_whitespace)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_no_match_returns_empty_list():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, content="Python ogreniyor")
        db.commit()

        results = search_memories(db, user.id, query="nonexistent_search_term_xyz")
        assert results == []
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


# --------------------------------------------------------------------------
# FILTRELER
# --------------------------------------------------------------------------


def test_status_filter_works():
    db = SessionLocal()
    user = None
    memory_confirmed = None
    memory_candidate = None
    try:
        user = _make_user(db)
        memory_confirmed = _make_memory(
            db, user, status=MemoryStatus.CONFIRMED.value
        )
        memory_candidate = _make_memory(
            db, user, status=MemoryStatus.CANDIDATE.value
        )
        db.commit()

        results = search_memories(db, user.id, status=MemoryStatus.CONFIRMED.value)
        result_ids = {m.id for m in results}
        assert memory_confirmed.id in result_ids
        assert memory_candidate.id not in result_ids
    finally:
        _cleanup(
            db,
            user,
            memories=[m for m in (memory_confirmed, memory_candidate) if m],
        )
        db.close()


def test_memory_type_filter_works():
    db = SessionLocal()
    user = None
    memory_skill = None
    memory_project = None
    try:
        user = _make_user(db)
        memory_skill = _make_memory(db, user, type="SKILL")
        memory_project = _make_memory(db, user, type="PROJECT")
        db.commit()

        results = search_memories(db, user.id, memory_type="PROJECT")
        result_ids = {m.id for m in results}
        assert memory_project.id in result_ids
        assert memory_skill.id not in result_ids
    finally:
        _cleanup(
            db, user, memories=[m for m in (memory_skill, memory_project) if m]
        )
        db.close()


def test_min_confidence_filter_works():
    db = SessionLocal()
    user = None
    memory_low = None
    memory_high = None
    try:
        user = _make_user(db)
        memory_low = _make_memory(db, user, confidence=0.2)
        memory_high = _make_memory(db, user, confidence=0.9)
        db.commit()

        results = search_memories(db, user.id, min_confidence=0.5)
        result_ids = {m.id for m in results}
        assert memory_high.id in result_ids
        assert memory_low.id not in result_ids
    finally:
        _cleanup(db, user, memories=[m for m in (memory_low, memory_high) if m])
        db.close()


def test_max_confidence_filter_works():
    db = SessionLocal()
    user = None
    memory_low = None
    memory_high = None
    try:
        user = _make_user(db)
        memory_low = _make_memory(db, user, confidence=0.2)
        memory_high = _make_memory(db, user, confidence=0.9)
        db.commit()

        results = search_memories(db, user.id, max_confidence=0.5)
        result_ids = {m.id for m in results}
        assert memory_low.id in result_ids
        assert memory_high.id not in result_ids
    finally:
        _cleanup(db, user, memories=[m for m in (memory_low, memory_high) if m])
        db.close()


def test_combined_filters_work():
    db = SessionLocal()
    user = None
    memory_match = None
    memory_wrong_type = None
    memory_wrong_status = None
    try:
        user = _make_user(db)
        memory_match = _make_memory(
            db,
            user,
            content="Rust ogreniyor",
            type="SKILL",
            status=MemoryStatus.CONFIRMED.value,
            confidence=0.8,
        )
        memory_wrong_type = _make_memory(
            db,
            user,
            content="Rust projesi",
            type="PROJECT",
            status=MemoryStatus.CONFIRMED.value,
            confidence=0.8,
        )
        memory_wrong_status = _make_memory(
            db,
            user,
            content="Rust ogreniyor eskiden",
            type="SKILL",
            status=MemoryStatus.CANDIDATE.value,
            confidence=0.8,
        )
        db.commit()

        results = search_memories(
            db,
            user.id,
            query="rust",
            status=MemoryStatus.CONFIRMED.value,
            memory_type="SKILL",
            min_confidence=0.5,
        )
        result_ids = {m.id for m in results}

        assert memory_match.id in result_ids
        assert memory_wrong_type.id not in result_ids
        assert memory_wrong_status.id not in result_ids
    finally:
        _cleanup(
            db,
            user,
            memories=[
                m
                for m in (memory_match, memory_wrong_type, memory_wrong_status)
                if m
            ],
        )
        db.close()


# --------------------------------------------------------------------------
# DETERMINISTIC ORDERING
# --------------------------------------------------------------------------


def test_deterministic_ordering_by_last_observed_at_desc():
    db = SessionLocal()
    user = None
    memory_older = None
    memory_newer = None
    try:
        user = _make_user(db)
        now = datetime.now(timezone.utc)
        memory_older = _make_memory(
            db, user, last_observed_at=now - timedelta(days=2)
        )
        memory_newer = _make_memory(db, user, last_observed_at=now)
        db.commit()

        results = search_memories(db, user.id)
        result_ids = [m.id for m in results]

        assert result_ids.index(memory_newer.id) < result_ids.index(memory_older.id)
    finally:
        _cleanup(
            db, user, memories=[m for m in (memory_older, memory_newer) if m]
        )
        db.close()


# --------------------------------------------------------------------------
# PAGINATION
# --------------------------------------------------------------------------


def test_limit_behavior():
    db = SessionLocal()
    user = None
    memories = []
    try:
        user = _make_user(db)
        for i in range(5):
            memories.append(_make_memory(db, user, content=f"memory {i}"))
        db.commit()

        results = search_memories(db, user.id, limit=2)
        assert len(results) == 2
    finally:
        _cleanup(db, user, memories=memories)
        db.close()


def test_offset_behavior():
    db = SessionLocal()
    user = None
    memories = []
    try:
        user = _make_user(db)
        now = datetime.now(timezone.utc)
        for i in range(5):
            memories.append(
                _make_memory(
                    db, user, last_observed_at=now - timedelta(minutes=i)
                )
            )
        db.commit()

        page_1 = search_memories(db, user.id, limit=2, offset=0)
        page_2 = search_memories(db, user.id, limit=2, offset=2)

        page_1_ids = {m.id for m in page_1}
        page_2_ids = {m.id for m in page_2}
        assert page_1_ids.isdisjoint(page_2_ids)
    finally:
        _cleanup(db, user, memories=memories)
        db.close()


def test_invalid_limit_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(InvalidMemoryPagination):
            search_memories(db, user.id, limit=0)
        with pytest.raises(InvalidMemoryPagination):
            search_memories(db, user.id, limit=101)
    finally:
        _cleanup(db, user)
        db.close()


def test_invalid_offset_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(InvalidMemoryPagination):
            search_memories(db, user.id, offset=-1)
    finally:
        _cleanup(db, user)
        db.close()


# --------------------------------------------------------------------------
# VALIDATION
# --------------------------------------------------------------------------


def test_invalid_status_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(InvalidMemoryStatusTransition):
            search_memories(db, user.id, status="NOT_A_REAL_STATUS")
    finally:
        _cleanup(db, user)
        db.close()


def test_invalid_memory_type_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(InvalidMemoryType):
            search_memories(db, user.id, memory_type="NOT_A_REAL_TYPE")
    finally:
        _cleanup(db, user)
        db.close()


def test_invalid_confidence_values_are_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(InvalidMemoryConfidence):
            search_memories(db, user.id, min_confidence=-0.1)
        with pytest.raises(InvalidMemoryConfidence):
            search_memories(db, user.id, max_confidence=1.1)
    finally:
        _cleanup(db, user)
        db.close()


def test_min_confidence_greater_than_max_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(InvalidMemoryConfidence):
            search_memories(db, user.id, min_confidence=0.8, max_confidence=0.2)
    finally:
        _cleanup(db, user)
        db.close()


# --------------------------------------------------------------------------
# READ-ONLY DAVRANIS
# --------------------------------------------------------------------------


def test_commit_is_not_called():
    db = SessionLocal()
    user = None
    memory = None
    original_commit = db.commit
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        commit_mock = MagicMock()
        db.commit = commit_mock

        search_memories(db, user.id)

        assert commit_mock.call_count == 0
    finally:
        db.commit = original_commit
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_flush_is_not_called():
    db = SessionLocal()
    user = None
    memory = None
    original_flush = db.flush
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        flush_mock = MagicMock()
        db.flush = flush_mock

        search_memories(db, user.id)

        assert flush_mock.call_count == 0
    finally:
        db.flush = original_flush
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_add_is_not_called():
    db = SessionLocal()
    user = None
    memory = None
    original_add = db.add
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        add_mock = MagicMock()
        db.add = add_mock

        search_memories(db, user.id)

        assert add_mock.call_count == 0
    finally:
        db.add = original_add
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()