import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from app.core.database import SessionLocal
from app.models import Conversation, Memory, MemoryHistory, MemorySource, Message, User
from app.models.memory_lifecycle import (
    InvalidMemoryPagination,
    InvalidMemoryStatusTransition,
    InvalidMemoryType,
    MemoryNotFound,
    MemoryStatus,
)
from app.services.memory_retrieval_service import (
    get_memory_by_id,
    list_active_memories,
    list_memories_by_status,
)
from app.services.memory_service import create_memory


def _make_user(db) -> User:
    unique_suffix = uuid.uuid4().hex[:8]
    user = User(
        email=f"retrieval_test_{unique_suffix}@axiomcortex.test",
        display_name="Retrieval Test User",
    )
    db.add(user)
    db.flush()
    return user


def _make_memory(
    db,
    user: User,
    *,
    status: str = MemoryStatus.CONFIRMED.value,
    type: str = "SKILL",
    last_observed_at: datetime | None = None,
    created_at: datetime | None = None,
) -> Memory:
    now = last_observed_at or datetime.now(timezone.utc)
    memory = create_memory(
        db,
        user_id=user.id,
        type=type,
        content="retrieval test memory",
        confidence=0.5,
        first_observed_at=now,
        last_observed_at=now,
        status=status,
    )
    if created_at is not None:
        # created_at server_default oldugu icin flush sonrasi elle
        # override ediyoruz - yalnizca sorting testleri icin gerekli.
        memory.created_at = created_at
        db.flush()
    return memory


def _cleanup(db, *users_with_memories: tuple[User, list[Memory]]):
    """
    users_with_memories: [(user, [memory1, memory2, ...]), ...]
    FK bagimliliklarina uygun sirayla temizler.
    """
    for user, memories in users_with_memories:
        for mem in memories:
            db.query(MemoryHistory).filter(MemoryHistory.memory_id == mem.id).delete()
            db.query(MemorySource).filter(MemorySource.memory_id == mem.id).delete()
        for mem in memories:
            db.query(Memory).filter(Memory.id == mem.id).update(
                {"superseded_by_id": None}
            )
        db.flush()
        for mem in memories:
            db.query(Memory).filter(Memory.id == mem.id).delete()
        db.query(User).filter(User.id == user.id).delete()
    db.commit()


# --------------------------------------------------------------------------
# BASIC RETRIEVAL (1-2)
# --------------------------------------------------------------------------


def test_get_memory_by_id_returns_correct_memory():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        result = get_memory_by_id(db, user.id, memory.id)
        assert result.id == memory.id
        assert result.content == memory.content
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_get_memory_by_id_raises_for_nonexistent_memory():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(MemoryNotFound):
            get_memory_by_id(db, user.id, uuid.uuid4())
    finally:
        _cleanup(db, (user, []))
        db.close()


# --------------------------------------------------------------------------
# USER ISOLATION (3-4)
# --------------------------------------------------------------------------


def test_user_a_cannot_see_user_b_memory():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_b = _make_memory(db, user_b)
        db.commit()

        # cross-user erisim MemoryNotFound firlatmali (var oldugunu
        # aciga cikarmadan)
        with pytest.raises(MemoryNotFound):
            get_memory_by_id(db, user_a.id, memory_b.id)
    finally:
        _cleanup(db, (user_a, []), (user_b, [memory_b] if memory_b else []))
        db.close()


def test_user_a_list_only_contains_own_memories():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_a = None
    memory_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_a = _make_memory(db, user_a)
        memory_b = _make_memory(db, user_b)
        db.commit()

        results = list_active_memories(db, user_a.id)
        result_ids = {m.id for m in results}

        assert memory_a.id in result_ids
        assert memory_b.id not in result_ids
    finally:
        _cleanup(
            db,
            (user_a, [memory_a] if memory_a else []),
            (user_b, [memory_b] if memory_b else []),
        )
        db.close()


# --------------------------------------------------------------------------
# ACTIVE MEMORIES (5-10)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status",
    [
        MemoryStatus.CONFIRMED.value,
        MemoryStatus.CANDIDATE.value,
        MemoryStatus.UNCERTAIN.value,
        MemoryStatus.CONFLICTED.value,
    ],
)
def test_active_statuses_are_included(status):
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=status)
        db.commit()

        results = list_active_memories(db, user.id)
        assert any(m.id == memory.id for m in results)
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_superseded_is_excluded_from_active():
    db = SessionLocal()
    user = None
    memory_old = None
    memory_new = None
    try:
        user = _make_user(db)
        memory_old = _make_memory(db, user, status=MemoryStatus.CONFIRMED.value)
        memory_new = _make_memory(db, user, status=MemoryStatus.CONFIRMED.value)
        db.commit()

        from app.services.memory_service import supersede_memory

        supersede_memory(db, memory_old, memory_new)
        db.commit()

        results = list_active_memories(db, user.id)
        result_ids = {m.id for m in results}
        assert memory_old.id not in result_ids
        assert memory_new.id in result_ids
    finally:
        _cleanup(db, (user, [memory_old, memory_new] if memory_old else []))
        db.close()


def test_archived_is_excluded_from_active():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.CANDIDATE.value)
        db.commit()

        from app.services.memory_service import archive_memory

        archive_memory(db, memory)
        db.commit()

        results = list_active_memories(db, user.id)
        assert not any(m.id == memory.id for m in results)
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


# --------------------------------------------------------------------------
# TYPE FILTERING (11-13)
# --------------------------------------------------------------------------


def test_project_type_filter_works():
    db = SessionLocal()
    user = None
    memory_project = None
    memory_fact = None
    try:
        user = _make_user(db)
        memory_project = _make_memory(db, user, type="PROJECT")
        memory_fact = _make_memory(db, user, type="FACT")
        db.commit()

        results = list_active_memories(db, user.id, memory_type="PROJECT")
        result_ids = {m.id for m in results}
        assert memory_project.id in result_ids
        assert memory_fact.id not in result_ids
    finally:
        _cleanup(db, (user, [memory_project, memory_fact] if memory_project else []))
        db.close()


def test_fact_type_filter_works():
    db = SessionLocal()
    user = None
    memory_project = None
    memory_fact = None
    try:
        user = _make_user(db)
        memory_project = _make_memory(db, user, type="PROJECT")
        memory_fact = _make_memory(db, user, type="FACT")
        db.commit()

        results = list_active_memories(db, user.id, memory_type="FACT")
        result_ids = {m.id for m in results}
        assert memory_fact.id in result_ids
        assert memory_project.id not in result_ids
    finally:
        _cleanup(db, (user, [memory_project, memory_fact] if memory_project else []))
        db.close()


def test_invalid_memory_type_filter_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(InvalidMemoryType):
            list_active_memories(db, user.id, memory_type="NOT_A_REAL_TYPE")
    finally:
        _cleanup(db, (user, []))
        db.close()


# --------------------------------------------------------------------------
# STATUS FILTERING (14-17)
# --------------------------------------------------------------------------


def test_status_filter_confirmed_works():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.CONFIRMED.value)
        db.commit()

        results = list_memories_by_status(db, user.id, MemoryStatus.CONFIRMED.value)
        assert any(m.id == memory.id for m in results)
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_status_filter_archived_returned_when_explicitly_requested():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.CANDIDATE.value)
        db.commit()

        from app.services.memory_service import archive_memory

        archive_memory(db, memory)
        db.commit()

        # active listede olmamali
        active_results = list_active_memories(db, user.id)
        assert not any(m.id == memory.id for m in active_results)

        # ama status filtresiyle ozellikle istenince gelmeli
        archived_results = list_memories_by_status(
            db, user.id, MemoryStatus.ARCHIVED.value
        )
        assert any(m.id == memory.id for m in archived_results)
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_status_filter_superseded_returned_when_explicitly_requested():
    db = SessionLocal()
    user = None
    memory_old = None
    memory_new = None
    try:
        user = _make_user(db)
        memory_old = _make_memory(db, user, status=MemoryStatus.CONFIRMED.value)
        memory_new = _make_memory(db, user, status=MemoryStatus.CONFIRMED.value)
        db.commit()

        from app.services.memory_service import supersede_memory

        supersede_memory(db, memory_old, memory_new)
        db.commit()

        results = list_memories_by_status(db, user.id, MemoryStatus.SUPERSEDED.value)
        assert any(m.id == memory_old.id for m in results)
    finally:
        _cleanup(db, (user, [memory_old, memory_new] if memory_old else []))
        db.close()


def test_invalid_status_filter_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(InvalidMemoryStatusTransition):
            list_memories_by_status(db, user.id, "NOT_A_REAL_STATUS")
    finally:
        _cleanup(db, (user, []))
        db.close()


# --------------------------------------------------------------------------
# SORTING (18-19)
# --------------------------------------------------------------------------


def test_sorting_by_last_observed_at_desc():
    db = SessionLocal()
    user = None
    memory_older = None
    memory_newer = None
    try:
        user = _make_user(db)
        now = datetime.now(timezone.utc)
        memory_older = _make_memory(db, user, last_observed_at=now - timedelta(days=2))
        memory_newer = _make_memory(db, user, last_observed_at=now)
        db.commit()

        results = list_active_memories(db, user.id)
        result_ids = [m.id for m in results]

        assert result_ids.index(memory_newer.id) < result_ids.index(memory_older.id)
    finally:
        _cleanup(db, (user, [memory_older, memory_newer] if memory_older else []))
        db.close()


def test_sorting_tiebreak_by_created_at_desc():
    db = SessionLocal()
    user = None
    memory_older = None
    memory_newer = None
    try:
        user = _make_user(db)
        shared_observed_at = datetime.now(timezone.utc)
        base_created_at = datetime.now(timezone.utc) - timedelta(days=10)

        memory_older = _make_memory(
            db, user, last_observed_at=shared_observed_at, created_at=base_created_at
        )
        memory_newer = _make_memory(
            db,
            user,
            last_observed_at=shared_observed_at,
            created_at=base_created_at + timedelta(seconds=1),
        )
        db.commit()

        results = list_active_memories(db, user.id)
        result_ids = [m.id for m in results]

        assert result_ids.index(memory_newer.id) < result_ids.index(memory_older.id)
    finally:
        _cleanup(db, (user, [memory_older, memory_newer] if memory_older else []))
        db.close()


# --------------------------------------------------------------------------
# PAGINATION (20-24)
# --------------------------------------------------------------------------


def test_limit_works():
    db = SessionLocal()
    user = None
    memories = []
    try:
        user = _make_user(db)
        for _ in range(5):
            memories.append(_make_memory(db, user))
        db.commit()

        results = list_active_memories(db, user.id, limit=2)
        assert len(results) == 2
    finally:
        _cleanup(db, (user, memories))
        db.close()


def test_offset_works():
    db = SessionLocal()
    user = None
    memories = []
    try:
        user = _make_user(db)
        now = datetime.now(timezone.utc)
        for i in range(5):
            memories.append(
                _make_memory(db, user, last_observed_at=now - timedelta(minutes=i))
            )
        db.commit()

        page_1 = list_active_memories(db, user.id, limit=2, offset=0)
        page_2 = list_active_memories(db, user.id, limit=2, offset=2)

        page_1_ids = {m.id for m in page_1}
        page_2_ids = {m.id for m in page_2}
        assert page_1_ids.isdisjoint(page_2_ids)
    finally:
        _cleanup(db, (user, memories))
        db.close()


def test_limit_zero_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(InvalidMemoryPagination):
            list_active_memories(db, user.id, limit=0)
    finally:
        _cleanup(db, (user, []))
        db.close()


def test_limit_above_max_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(InvalidMemoryPagination):
            list_active_memories(db, user.id, limit=101)
    finally:
        _cleanup(db, (user, []))
        db.close()


def test_negative_offset_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(InvalidMemoryPagination):
            list_active_memories(db, user.id, offset=-1)
    finally:
        _cleanup(db, (user, []))
        db.close()


# --------------------------------------------------------------------------
# REGRESSION (25-28)
# --------------------------------------------------------------------------


def test_regression_health_check_still_passes():
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "Axiom Cortex"}


def test_regression_user_conversation_message_still_works():
    db = SessionLocal()
    user = None
    conversation = None
    message = None
    try:
        user = _make_user(db)
        conversation = Conversation(
            user_id=user.id,
            provider="claude",
            source_type="live_api",
            started_at=datetime.now(timezone.utc),
        )
        db.add(conversation)
        db.flush()
        message = Message(
            conversation_id=conversation.id,
            role="user",
            content="regression test message",
            sequence_index=1,
            sent_at=datetime.now(timezone.utc),
        )
        db.add(message)
        db.commit()
        db.refresh(conversation)

        assert conversation.messages[0].id == message.id
    finally:
        db.query(Message).filter(Message.id == message.id).delete() if message else None
        db.query(Conversation).filter(
            Conversation.id == conversation.id
        ).delete() if conversation else None
        db.query(User).filter(User.id == user.id).delete() if user else None
        db.commit()
        db.close()


def test_regression_memory_model_relationships_still_work():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()
        db.refresh(user)

        assert any(m.id == memory.id for m in user.memories)
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_regression_memory_lifecycle_transition_still_works():
    from app.services.memory_service import transition_memory_status

    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.CANDIDATE.value)
        db.commit()

        transition_memory_status(db, memory, MemoryStatus.CONFIRMED.value)
        db.commit()
        db.refresh(memory)

        assert memory.status == MemoryStatus.CONFIRMED.value
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


# --------------------------------------------------------------------------
# TASK 12 - GET_MEMORY_BY_ID SOZLESME SAGLAMLASTIRMA TESTLERI
# --------------------------------------------------------------------------


def test_same_memory_id_different_users_only_owner_succeeds():
    """
    Ayni memory_id, once yanlis user_id ile (reddedilmeli), sonra dogru
    user_id ile (basarili olmali) sorgulanir. Hem user_id hem memory_id
    filtresinin AYNI sorguda birlikte uygulandigini davranissal olarak
    dogrular (SQL seviyesinde iki kosul da WHERE icinde).
    """
    db = SessionLocal()
    user_owner = None
    user_stranger = None
    memory = None
    try:
        user_owner = _make_user(db)
        user_stranger = _make_user(db)
        memory = _make_memory(db, user_owner)
        db.commit()

        with pytest.raises(MemoryNotFound):
            get_memory_by_id(db, user_stranger.id, memory.id)

        result = get_memory_by_id(db, user_owner.id, memory.id)
        assert result.id == memory.id
    finally:
        _cleanup(
            db,
            (user_owner, [memory] if memory else []),
            (user_stranger, []),
        )
        db.close()


def test_get_memory_by_id_does_not_call_commit():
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

        get_memory_by_id(db, user.id, memory.id)

        assert commit_mock.call_count == 0
    finally:
        db.commit = original_commit
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_get_memory_by_id_does_not_call_flush():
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

        get_memory_by_id(db, user.id, memory.id)

        assert flush_mock.call_count == 0
    finally:
        db.flush = original_flush
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_get_memory_by_id_does_not_call_add():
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

        get_memory_by_id(db, user.id, memory.id)

        assert add_mock.call_count == 0
    finally:
        db.add = original_add
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_get_memory_by_id_does_not_modify_memory():
    """
    get_memory_by_id cagrisinin, dondurdugu Memory nesnesinin hicbir
    alanini degistirmedigini dogrular (confidence, status, content,
    updated_at oncesi/sonrasi ayni kalmali).
    """
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        original_status = memory.status
        original_confidence = memory.confidence
        original_content = memory.content
        original_updated_at = memory.updated_at

        result = get_memory_by_id(db, user.id, memory.id)

        assert result.status == original_status
        assert result.confidence == original_confidence
        assert result.content == original_content
        assert result.updated_at == original_updated_at
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_get_memory_by_id_returns_memory_instance():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        result = get_memory_by_id(db, user.id, memory.id)

        assert isinstance(result, Memory)
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()