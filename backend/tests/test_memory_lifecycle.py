import math
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.database import SessionLocal
from app.models import (
    ConflictGroup,
    ConflictGroupMember,
    Conversation,
    Memory,
    MemoryHistory,
    MemorySource,
    Message,
    User,
)
from app.models.memory_lifecycle import (
    InvalidConflictGroupStatus,
    InvalidMemoryConfidence,
    InvalidMemoryOwnership,
    InvalidMemorySource,
    InvalidMemoryStatusTransition,
    InvalidMemorySupersession,
    InvalidMemoryTemporalRange,
    InvalidMemoryType,
    MemoryStatus,
    validate_conflict_group_status,
    validate_confidence,
    validate_memory_type,
    validate_status_transition,
    validate_temporal_range,
)
from app.services.memory_service import (
    archive_memory,
    create_memory,
    create_memory_source,
    supersede_memory,
    transition_memory_status,
)


# --------------------------------------------------------------------------
# Yardimci fonksiyonlar
# --------------------------------------------------------------------------


def _make_user(db) -> User:
    unique_suffix = uuid.uuid4().hex[:8]
    user = User(
        email=f"lifecycle_test_{unique_suffix}@axiomcortex.test",
        display_name="Lifecycle Test User",
    )
    db.add(user)
    db.flush()
    return user


def _make_conversation(db, user: User) -> Conversation:
    conversation = Conversation(
        user_id=user.id,
        provider="claude",
        source_type="live_api",
        title="Lifecycle test conversation",
        started_at=datetime.now(timezone.utc),
    )
    db.add(conversation)
    db.flush()
    return conversation


def _make_message(db, conversation: Conversation, sequence_index: int = 1) -> Message:
    message = Message(
        conversation_id=conversation.id,
        role="user",
        content="lifecycle test message content",
        sequence_index=sequence_index,
        sent_at=datetime.now(timezone.utc),
    )
    db.add(message)
    db.flush()
    return message


def _make_memory(db, user: User, status: str = MemoryStatus.CANDIDATE.value) -> Memory:
    now = datetime.now(timezone.utc)
    return create_memory(
        db,
        user_id=user.id,
        type="SKILL",
        content="lifecycle test memory",
        confidence=0.5,
        first_observed_at=now,
        last_observed_at=now,
        status=status,
    )


def _cleanup(db, *, user=None, conversation=None, message=None, memory=None,
             memory_b=None, conflict_group=None):
    if conflict_group is not None:
        db.query(ConflictGroupMember).filter(
            ConflictGroupMember.conflict_group_id == conflict_group.id
        ).delete()
        db.query(ConflictGroup).filter(
            ConflictGroup.id == conflict_group.id
        ).delete()
    for mem in (memory, memory_b):
        if mem is not None:
            db.query(MemoryHistory).filter(
                MemoryHistory.memory_id == mem.id
            ).delete()
            db.query(MemorySource).filter(
                MemorySource.memory_id == mem.id
            ).delete()
    # once superseded_by referanslarini temizle (self-referencing FK)
    for mem in (memory, memory_b):
        if mem is not None:
            db.query(Memory).filter(Memory.id == mem.id).update(
                {"superseded_by_id": None}
            )
    db.flush()
    for mem in (memory, memory_b):
        if mem is not None:
            db.query(Memory).filter(Memory.id == mem.id).delete()
    if message is not None:
        db.query(Message).filter(Message.id == message.id).delete()
    if conversation is not None:
        db.query(Conversation).filter(Conversation.id == conversation.id).delete()
    if user is not None:
        db.query(User).filter(User.id == user.id).delete()
    db.commit()


# --------------------------------------------------------------------------
# STATUS - gecerli gecisler (1-10)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "from_status,to_status",
    [
        (MemoryStatus.CANDIDATE.value, MemoryStatus.CONFIRMED.value),
        (MemoryStatus.CANDIDATE.value, MemoryStatus.UNCERTAIN.value),
        (MemoryStatus.CANDIDATE.value, MemoryStatus.ARCHIVED.value),
        (MemoryStatus.CONFIRMED.value, MemoryStatus.SUPERSEDED.value),
        (MemoryStatus.CONFIRMED.value, MemoryStatus.CONFLICTED.value),
        (MemoryStatus.CONFIRMED.value, MemoryStatus.ARCHIVED.value),
        (MemoryStatus.UNCERTAIN.value, MemoryStatus.CONFIRMED.value),
        (MemoryStatus.UNCERTAIN.value, MemoryStatus.CONFLICTED.value),
        (MemoryStatus.CONFLICTED.value, MemoryStatus.CONFIRMED.value),
        (MemoryStatus.CONFLICTED.value, MemoryStatus.SUPERSEDED.value),
    ],
)
def test_valid_status_transitions_succeed(from_status, to_status):
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=from_status)
        db.commit()

        transition_memory_status(db, memory, to_status)
        db.commit()
        db.refresh(memory)

        assert memory.status == to_status
    finally:
        _cleanup(db, user=user, memory=memory)
        db.close()


# --------------------------------------------------------------------------
# INVALID TRANSITIONS (11-15)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "from_status,to_status",
    [
        (MemoryStatus.SUPERSEDED.value, MemoryStatus.CONFIRMED.value),  # 11
        (MemoryStatus.ARCHIVED.value, MemoryStatus.CONFLICTED.value),  # 12
        (MemoryStatus.ARCHIVED.value, MemoryStatus.CONFIRMED.value),  # 13
        (MemoryStatus.SUPERSEDED.value, MemoryStatus.CANDIDATE.value),  # 14
        (MemoryStatus.SUPERSEDED.value, MemoryStatus.UNCERTAIN.value),  # 15a
        (MemoryStatus.SUPERSEDED.value, MemoryStatus.CONFLICTED.value),  # 15b
        (MemoryStatus.ARCHIVED.value, MemoryStatus.CANDIDATE.value),  # 15c
    ],
)
def test_invalid_status_transitions_are_rejected(from_status, to_status):
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=from_status)
        db.commit()

        with pytest.raises(InvalidMemoryStatusTransition):
            transition_memory_status(db, memory, to_status)

        db.refresh(memory)
        assert memory.status == from_status
    finally:
        _cleanup(db, user=user, memory=memory)
        db.close()


def test_validate_status_transition_raises_for_undefined_source_status():
    with pytest.raises(InvalidMemoryStatusTransition):
        validate_status_transition("NOT_A_REAL_STATUS", MemoryStatus.CONFIRMED.value)


# --------------------------------------------------------------------------
# SUPERSESSION (16-20)
# --------------------------------------------------------------------------


def test_supersede_memory_same_user_succeeds():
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
        db.refresh(memory_old)

        assert memory_old.status == MemoryStatus.SUPERSEDED.value
        assert memory_old.superseded_by_id == memory_new.id
    finally:
        _cleanup(db, user=user, memory=memory_old, memory_b=memory_new)
        db.close()


def test_cross_user_supersession_is_rejected():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_old = None
    memory_new = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_old = _make_memory(db, user_a, status=MemoryStatus.CONFIRMED.value)
        memory_new = _make_memory(db, user_b, status=MemoryStatus.CONFIRMED.value)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            supersede_memory(db, memory_old, memory_new)

        db.refresh(memory_old)
        assert memory_old.status == MemoryStatus.CONFIRMED.value
        assert memory_old.superseded_by_id is None
    finally:
        _cleanup(db, user=user_a, memory=memory_old)
        _cleanup(db, user=user_b, memory=memory_new)
        db.close()


def test_self_supersession_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.CONFIRMED.value)
        db.commit()

        with pytest.raises(InvalidMemorySupersession):
            supersede_memory(db, memory, memory)
    finally:
        _cleanup(db, user=user, memory=memory)
        db.close()


def test_supersede_with_inactive_new_memory_is_rejected():
    db = SessionLocal()
    user = None
    memory_old = None
    memory_new = None
    try:
        user = _make_user(db)
        memory_old = _make_memory(db, user, status=MemoryStatus.CONFIRMED.value)
        memory_new = _make_memory(db, user, status=MemoryStatus.CANDIDATE.value)
        db.commit()
        transition_memory_status(db, memory_new, MemoryStatus.ARCHIVED.value)
        db.commit()
        db.refresh(memory_new)

        with pytest.raises(InvalidMemorySupersession):
            supersede_memory(db, memory_old, memory_new)
    finally:
        _cleanup(db, user=user, memory=memory_old, memory_b=memory_new)
        db.close()


# --------------------------------------------------------------------------
# CONFIDENCE (21-26)
# --------------------------------------------------------------------------


def test_confidence_zero_is_accepted():
    validate_confidence(0.0)


def test_confidence_one_is_accepted():
    validate_confidence(1.0)


def test_negative_confidence_is_rejected():
    with pytest.raises(InvalidMemoryConfidence):
        validate_confidence(-0.01)


def test_confidence_above_one_is_rejected():
    with pytest.raises(InvalidMemoryConfidence):
        validate_confidence(1.01)


def test_nan_confidence_is_rejected():
    with pytest.raises(InvalidMemoryConfidence):
        validate_confidence(math.nan)


def test_infinite_confidence_is_rejected():
    with pytest.raises(InvalidMemoryConfidence):
        validate_confidence(math.inf)


# --------------------------------------------------------------------------
# TEMPORAL (27-29)
# --------------------------------------------------------------------------


def test_first_observed_after_last_observed_is_rejected():
    now = datetime.now(timezone.utc)
    earlier = now - timedelta(days=1)
    with pytest.raises(InvalidMemoryTemporalRange):
        validate_temporal_range(first_observed_at=now, last_observed_at=earlier)


def test_first_observed_before_or_equal_last_observed_is_accepted():
    now = datetime.now(timezone.utc)
    later = now + timedelta(days=1)
    validate_temporal_range(first_observed_at=now, last_observed_at=later)
    validate_temporal_range(first_observed_at=now, last_observed_at=now)


def test_valid_last_confirmed_at_is_accepted():
    now = datetime.now(timezone.utc)
    later = now + timedelta(days=1)
    validate_temporal_range(
        first_observed_at=now, last_observed_at=later, last_confirmed_at=now
    )


def test_naive_datetime_is_rejected():
    naive_now = datetime.now()
    aware_now = datetime.now(timezone.utc)
    with pytest.raises(InvalidMemoryTemporalRange):
        validate_temporal_range(
            first_observed_at=naive_now, last_observed_at=aware_now
        )


# --------------------------------------------------------------------------
# SOURCE (30-32)
# --------------------------------------------------------------------------


def test_source_type_message_with_message_id_succeeds():
    db = SessionLocal()
    user = None
    conversation = None
    message = None
    memory = None
    try:
        user = _make_user(db)
        conversation = _make_conversation(db, user)
        message = _make_message(db, conversation)
        memory = _make_memory(db, user)
        db.commit()

        source = create_memory_source(
            db,
            memory=memory,
            source_type="message",
            extraction_confidence=0.7,
            observed_at=datetime.now(timezone.utc),
            message=message,
        )
        db.commit()

        assert source.message_id == message.id
    finally:
        _cleanup(db, user=user, conversation=conversation, message=message, memory=memory)
        db.close()


def test_source_type_message_without_message_id_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemorySource):
            create_memory_source(
                db,
                memory=memory,
                source_type="message",
                extraction_confidence=0.7,
                observed_at=datetime.now(timezone.utc),
                message=None,
            )
    finally:
        _cleanup(db, user=user, memory=memory)
        db.close()


def test_invalid_source_type_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemorySource):
            create_memory_source(
                db,
                memory=memory,
                source_type="not_a_real_source_type",
                extraction_confidence=0.7,
                observed_at=datetime.now(timezone.utc),
            )
    finally:
        _cleanup(db, user=user, memory=memory)
        db.close()


# --------------------------------------------------------------------------
# TYPE (33-34)
# --------------------------------------------------------------------------


def test_valid_memory_type_is_accepted():
    validate_memory_type("SKILL")


def test_invalid_memory_type_is_rejected():
    with pytest.raises(InvalidMemoryType):
        validate_memory_type("NOT_A_REAL_TYPE")


# --------------------------------------------------------------------------
# CONFLICT (35-36)
# --------------------------------------------------------------------------


def test_valid_conflict_group_status_is_accepted():
    validate_conflict_group_status("UNRESOLVED")


def test_invalid_conflict_group_status_is_rejected():
    with pytest.raises(InvalidConflictGroupStatus):
        validate_conflict_group_status("NOT_A_REAL_STATUS")


# --------------------------------------------------------------------------
# OWNERSHIP (37-38)
# --------------------------------------------------------------------------


def test_cross_user_provenance_is_rejected():
    db = SessionLocal()
    user_a = None
    user_b = None
    conversation = None
    message = None
    memory = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        conversation = _make_conversation(db, user_b)
        message = _make_message(db, conversation)
        memory = _make_memory(db, user_a)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            create_memory_source(
                db,
                memory=memory,
                source_type="message",
                extraction_confidence=0.7,
                observed_at=datetime.now(timezone.utc),
                message=message,
            )
    finally:
        _cleanup(db, user=user_a, memory=memory)
        _cleanup(db, user=user_b, conversation=conversation, message=message)
        db.close()


def test_cross_user_supersession_is_rejected_ownership_check():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_old = None
    memory_new = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_old = _make_memory(db, user_a, status=MemoryStatus.CONFIRMED.value)
        memory_new = _make_memory(db, user_b, status=MemoryStatus.CONFIRMED.value)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            supersede_memory(db, memory_old, memory_new)
    finally:
        _cleanup(db, user=user_a, memory=memory_old)
        _cleanup(db, user=user_b, memory=memory_new)
        db.close()


# --------------------------------------------------------------------------
# ARCHIVE - ekstra: ARCHIVED -> ARCHIVED domain exception firlatmali
# --------------------------------------------------------------------------


def test_archiving_already_archived_memory_raises():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user, status=MemoryStatus.CANDIDATE.value)
        db.commit()

        archive_memory(db, memory)
        db.commit()
        db.refresh(memory)
        assert memory.status == MemoryStatus.ARCHIVED.value

        with pytest.raises(InvalidMemoryStatusTransition):
            archive_memory(db, memory)
    finally:
        _cleanup(db, user=user, memory=memory)
        db.close()


# --------------------------------------------------------------------------
# REGRESSION (39-41)
# --------------------------------------------------------------------------


def test_regression_health_check_still_passes():
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "Axiom Cortex"}


def test_regression_user_conversation_message_relationship_still_works():
    db = SessionLocal()
    user = None
    conversation = None
    message = None
    try:
        user = _make_user(db)
        conversation = _make_conversation(db, user)
        message = _make_message(db, conversation)
        db.commit()
        db.refresh(conversation)
        db.refresh(user)

        assert conversation.messages[0].id == message.id
        assert user.conversations[0].id == conversation.id
    finally:
        _cleanup(db, user=user, conversation=conversation, message=message)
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

        assert memory.user_id == user.id
        assert any(m.id == memory.id for m in user.memories)
    finally:
        _cleanup(db, user=user, memory=memory)
        db.close()