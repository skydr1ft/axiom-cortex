import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.database import SessionLocal
from app.models import (
    ConflictGroupMember,
    Memory,
    MemoryHistory,
    MemorySource,
    User,
)
from app.models.memory_lifecycle import (
    InvalidMemoryHistoryEntry,
    InvalidMemoryTemporalRange,
    MemoryHistoryNotFound,
    MemoryNotFound,
    MemoryStatus,
)
from app.services.memory_history_service import (
    create_memory_history,
    get_memory_history,
    get_memory_history_entry_by_id,
)
from app.services.memory_service import (
    archive_memory,
    create_memory,
    supersede_memory,
    transition_memory_status,
)


# --------------------------------------------------------------------------
# Yardimci fonksiyonlar
# --------------------------------------------------------------------------


def _make_user(db) -> User:
    unique_suffix = uuid.uuid4().hex[:8]
    user = User(
        email=f"history_test_{unique_suffix}@axiomcortex.test",
        display_name="History Test User",
    )
    db.add(user)
    db.flush()
    return user


def _make_memory(db, user: User, status: str = MemoryStatus.CANDIDATE.value) -> Memory:
    now = datetime.now(timezone.utc)
    return create_memory(
        db,
        user_id=user.id,
        type="SKILL",
        content="history test memory",
        confidence=0.5,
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
# USER ISOLATION TESTLERI (bolum 9, A-E)
# --------------------------------------------------------------------------


def test_A_user_a_can_create_history_for_own_memory():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        entry = create_memory_history(
            db, user.id, memory.id, "content", "old", "new", "manual_edit"
        )
        db.commit()

        assert entry.memory_id == memory.id
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_B_user_a_cannot_create_history_for_user_b_memory():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_b = _make_memory(db, user_b)
        db.commit()

        with pytest.raises(MemoryNotFound):
            create_memory_history(
                db, user_a.id, memory_b.id, "content", "old", "new", "manual_edit"
            )
    finally:
        _cleanup(db, user_a)
        _cleanup(db, user_b, memories=[memory_b] if memory_b else [])
        db.close()


def test_C_user_a_cannot_read_user_b_history_by_id():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_b = None
    entry_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_b = _make_memory(db, user_b)
        db.commit()

        entry_b = create_memory_history(
            db, user_b.id, memory_b.id, "content", "old", "new", "manual_edit"
        )
        db.commit()

        with pytest.raises(MemoryHistoryNotFound):
            get_memory_history_entry_by_id(db, user_a.id, entry_b.id)
    finally:
        _cleanup(db, user_a)
        _cleanup(db, user_b, memories=[memory_b] if memory_b else [])
        db.close()


def test_D_user_a_cannot_read_user_b_memory_history_by_memory_id():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_b = _make_memory(db, user_b)
        db.commit()

        create_memory_history(
            db, user_b.id, memory_b.id, "content", "old", "new", "manual_edit"
        )
        db.commit()

        with pytest.raises(MemoryNotFound):
            get_memory_history(db, user_a.id, memory_b.id)
    finally:
        _cleanup(db, user_a)
        _cleanup(db, user_b, memories=[memory_b] if memory_b else [])
        db.close()


def test_E_history_retrieval_only_returns_own_user_records():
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

        create_memory_history(
            db, user_a.id, memory_a.id, "content", "old", "new", "manual_edit"
        )
        create_memory_history(
            db, user_b.id, memory_b.id, "content", "old", "new", "manual_edit"
        )
        db.commit()

        results_a = get_memory_history(db, user_a.id, memory_a.id)
        assert len(results_a) == 1
        assert all(h.memory_id == memory_a.id for h in results_a)
    finally:
        _cleanup(db, user_a, memories=[memory_a] if memory_a else [])
        _cleanup(db, user_b, memories=[memory_b] if memory_b else [])
        db.close()


# --------------------------------------------------------------------------
# VALIDATION TESTLERI (bolum 10)
# --------------------------------------------------------------------------


def test_nonexistent_memory_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(MemoryNotFound):
            create_memory_history(
                db, user.id, uuid.uuid4(), "content", "old", "new", "manual_edit"
            )
    finally:
        _cleanup(db, user)
        db.close()


def test_cross_user_memory_is_rejected():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_b = _make_memory(db, user_b)
        db.commit()

        with pytest.raises(MemoryNotFound):
            create_memory_history(
                db, user_a.id, memory_b.id, "content", "old", "new", "manual_edit"
            )
    finally:
        _cleanup(db, user_a)
        _cleanup(db, user_b, memories=[memory_b] if memory_b else [])
        db.close()


def test_empty_field_changed_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemoryHistoryEntry):
            create_memory_history(
                db, user.id, memory.id, "", "old", "new", "manual_edit"
            )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_empty_change_reason_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemoryHistoryEntry):
            create_memory_history(
                db, user.id, memory.id, "content", "old", "new", ""
            )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_naive_changed_at_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemoryTemporalRange):
            create_memory_history(
                db,
                user.id,
                memory.id,
                "content",
                "old",
                "new",
                "manual_edit",
                changed_at=datetime.now(),
            )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_valid_timezone_aware_changed_at_is_accepted():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        explicit_time = datetime.now(timezone.utc) - timedelta(days=1)
        entry = create_memory_history(
            db,
            user.id,
            memory.id,
            "content",
            "old",
            "new",
            "manual_edit",
            changed_at=explicit_time,
        )
        db.commit()
        db.refresh(entry)

        assert entry.changed_at == explicit_time
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_changed_at_defaults_when_not_provided():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        before = datetime.now(timezone.utc)
        entry = create_memory_history(
            db, user.id, memory.id, "content", "old", "new", "manual_edit"
        )
        db.commit()
        db.refresh(entry)
        after = datetime.now(timezone.utc)

        assert before <= entry.changed_at <= after
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_old_and_new_value_are_stored_correctly():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        entry = create_memory_history(
            db,
            user.id,
            memory.id,
            "content",
            "Unity ogreniyor",
            "Unreal Engine ogreniyor",
            "manual_edit",
        )
        db.commit()
        db.refresh(entry)

        assert entry.old_value == "Unity ogreniyor"
        assert entry.new_value == "Unreal Engine ogreniyor"
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_multiple_history_entries_can_be_created_for_same_memory():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        create_memory_history(
            db, user.id, memory.id, "content", "a", "b", "manual_edit"
        )
        create_memory_history(
            db, user.id, memory.id, "content", "b", "c", "manual_edit"
        )
        db.commit()

        results = get_memory_history(db, user.id, memory.id)
        assert len(results) == 2
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_history_is_append_only_no_update_function_exists():
    """
    memory_history_service modulunde update/delete fonksiyonlari
    olmadigini dogrular (bolum 5 gereksinimi).
    """
    import app.services.memory_history_service as service_module

    assert not hasattr(service_module, "update_memory_history")
    assert not hasattr(service_module, "delete_memory_history")


# --------------------------------------------------------------------------
# RETRIEVAL TESTLERI (bolum 11)
# --------------------------------------------------------------------------


def test_memory_history_is_returned_correctly():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        create_memory_history(
            db, user.id, memory.id, "content", "a", "b", "manual_edit"
        )
        db.commit()

        results = get_memory_history(db, user.id, memory.id)
        assert len(results) == 1
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_field_changed_filter_works():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        create_memory_history(
            db, user.id, memory.id, "content", "a", "b", "manual_edit"
        )
        create_memory_history(
            db, user.id, memory.id, "confidence", "0.5", "0.7", "manual_edit"
        )
        db.commit()

        results = get_memory_history(db, user.id, memory.id, field_changed="confidence")
        assert len(results) == 1
        assert results[0].field_changed == "confidence"
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_change_reason_filter_works():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        create_memory_history(
            db, user.id, memory.id, "content", "a", "b", "manual_edit"
        )
        create_memory_history(
            db, user.id, memory.id, "content", "b", "c", "user_correction"
        )
        db.commit()

        results = get_memory_history(
            db, user.id, memory.id, change_reason="user_correction"
        )
        assert len(results) == 1
        assert results[0].change_reason == "user_correction"
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_history_pagination_works():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        for i in range(5):
            create_memory_history(
                db, user.id, memory.id, "content", str(i), str(i + 1), "manual_edit"
            )
        db.commit()

        results = get_memory_history(db, user.id, memory.id, limit=2)
        assert len(results) == 2
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_history_limit_zero_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        from app.models.memory_lifecycle import InvalidMemoryPagination

        with pytest.raises(InvalidMemoryPagination):
            get_memory_history(db, user.id, memory.id, limit=0)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_history_limit_above_max_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        from app.models.memory_lifecycle import InvalidMemoryPagination

        with pytest.raises(InvalidMemoryPagination):
            get_memory_history(db, user.id, memory.id, limit=101)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_history_negative_offset_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        from app.models.memory_lifecycle import InvalidMemoryPagination

        with pytest.raises(InvalidMemoryPagination):
            get_memory_history(db, user.id, memory.id, offset=-1)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_changed_at_desc_sorting_works():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        now = datetime.now(timezone.utc)
        entry_old = create_memory_history(
            db, user.id, memory.id, "content", "a", "b", "manual_edit",
            changed_at=now - timedelta(days=2),
        )
        db.commit()
        entry_new = create_memory_history(
            db, user.id, memory.id, "content", "b", "c", "manual_edit",
            changed_at=now,
        )
        db.commit()

        results = get_memory_history(db, user.id, memory.id)
        result_ids = [h.id for h in results]
        assert result_ids.index(entry_new.id) < result_ids.index(entry_old.id)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_equal_changed_at_tiebreak_by_id_desc():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        shared_time = datetime.now(timezone.utc)
        entry_first = create_memory_history(
            db, user.id, memory.id, "content", "a", "b", "manual_edit",
            changed_at=shared_time,
        )
        db.commit()
        entry_second = create_memory_history(
            db, user.id, memory.id, "content", "b", "c", "manual_edit",
            changed_at=shared_time,
        )
        db.commit()

        results = get_memory_history(db, user.id, memory.id)
        result_ids = [h.id for h in results]
        # id DESC tiebreak: buyuk id (ikinci olusturulan) once gelmeli
        assert result_ids.index(max(entry_first.id, entry_second.id)) < result_ids.index(
            min(entry_first.id, entry_second.id)
        )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_history_entry_by_id_retrieval_is_correct():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        entry = create_memory_history(
            db, user.id, memory.id, "content", "a", "b", "manual_edit"
        )
        db.commit()

        fetched = get_memory_history_entry_by_id(db, user.id, entry.id)
        assert fetched.id == entry.id
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_nonexistent_history_id_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(MemoryHistoryNotFound):
            get_memory_history_entry_by_id(db, user.id, uuid.uuid4())
    finally:
        _cleanup(db, user)
        db.close()


# --------------------------------------------------------------------------
# LIFECYCLE INTEGRATION TESTLERI (bolum 12, A-G)
# --------------------------------------------------------------------------


def test_A_valid_status_transition_creates_history():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.CONFIRMED.value)
        db.commit()

        transition_memory_status(db, memory, MemoryStatus.SUPERSEDED.value)
        db.commit()

        results = get_memory_history(db, user.id, memory.id)
        assert any(
            h.field_changed == "status"
            and h.old_value == "CONFIRMED"
            and h.new_value == "SUPERSEDED"
            and h.change_reason == "status_transition"
            for h in results
        )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_B_archive_memory_creates_history():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.CANDIDATE.value)
        db.commit()

        archive_memory(db, memory)
        db.commit()

        results = get_memory_history(db, user.id, memory.id)
        assert any(
            h.field_changed == "status" and h.new_value == "ARCHIVED"
            for h in results
        )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_C_transition_memory_status_creates_history():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.CANDIDATE.value)
        db.commit()

        transition_memory_status(db, memory, MemoryStatus.CONFIRMED.value)
        db.commit()

        results = get_memory_history(db, user.id, memory.id)
        assert len(results) == 1
        assert results[0].old_value == "CANDIDATE"
        assert results[0].new_value == "CONFIRMED"
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_D_invalid_transition_does_not_create_history():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.ARCHIVED.value)
        db.commit()

        from app.models.memory_lifecycle import InvalidMemoryStatusTransition

        with pytest.raises(InvalidMemoryStatusTransition):
            transition_memory_status(db, memory, MemoryStatus.CONFIRMED.value)
        db.rollback()

        results = get_memory_history(db, user.id, memory.id)
        assert len(results) == 0
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_E_supersede_memory_creates_correct_history():
    db = SessionLocal()
    user = None
    memory_old = None
    memory_new = None
    try:
        user = _make_user(db)
        memory_old = _make_memory(db, user, status=MemoryStatus.CONFIRMED.value)
        memory_new = _make_memory(db, user, status=MemoryStatus.CONFIRMED.value)
        db.commit()

        supersede_memory(db, memory_old, memory_new)
        db.commit()

        results = get_memory_history(db, user.id, memory_old.id)
        assert len(results) == 2

        status_entries = [h for h in results if h.field_changed == "status"]
        superseded_by_entries = [
            h for h in results if h.field_changed == "superseded_by_id"
        ]
        assert len(status_entries) == 1
        assert status_entries[0].old_value == "CONFIRMED"
        assert status_entries[0].new_value == "SUPERSEDED"
        assert status_entries[0].change_reason == "superseded"

        assert len(superseded_by_entries) == 1
        assert superseded_by_entries[0].new_value == str(memory_new.id)
        assert superseded_by_entries[0].change_reason == "superseded"
    finally:
        _cleanup(db, user, memories=[memory_old, memory_new] if memory_old else [])
        db.close()


def test_F_failed_supersession_does_not_create_history():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.CONFIRMED.value)
        db.commit()

        from app.models.memory_lifecycle import InvalidMemorySupersession

        with pytest.raises(InvalidMemorySupersession):
            supersede_memory(db, memory, memory)
        db.rollback()

        results = get_memory_history(db, user.id, memory.id)
        assert len(results) == 0
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_G_transaction_rollback_discards_both_memory_and_history_mutation():
    """
    Basarili bir transition sonrasi commit edilmeden rollback yapilirsa,
    hem Memory.status hem de MemoryHistory kaydi birlikte geri alinmali.
    """
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.CANDIDATE.value)
        db.commit()

        transition_memory_status(db, memory, MemoryStatus.CONFIRMED.value)
        # KASITLI OLARAK commit yapilmiyor, rollback ediliyor
        db.rollback()

        db.refresh(memory)
        assert memory.status == MemoryStatus.CANDIDATE.value

        results = get_memory_history(db, user.id, memory.id)
        assert len(results) == 0
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


# --------------------------------------------------------------------------
# REGRESSION
# --------------------------------------------------------------------------


def test_regression_health_check_still_passes():
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "Axiom Cortex"}


def test_regression_memory_retrieval_still_works():
    from app.services.memory_retrieval_service import list_active_memories

    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        results = list_active_memories(db, user.id)
        assert any(m.id == memory.id for m in results)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()