import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.database import SessionLocal
from app.models import (
    ConflictGroupMember,
    Conversation,
    Memory,
    MemoryHistory,
    MemorySource,
    Message,
    User,
)
from app.models.memory_lifecycle import (
    InvalidMemoryConfidence,
    InvalidMemoryOwnership,
    InvalidMemoryPagination,
    InvalidMemorySource,
    InvalidMemoryTemporalRange,
    MemoryNotFound,
    MemorySourceNotFound,
)
from app.services.memory_service import create_memory
from app.services.memory_source_service import (
    create_memory_source,
    get_memory_source_by_id,
    get_memory_sources,
    list_memory_sources_for_conversation,
    list_memory_sources_for_message,
)


def _make_user(db) -> User:
    unique_suffix = uuid.uuid4().hex[:8]
    user = User(
        email=f"source_test_{unique_suffix}@axiomcortex.test",
        display_name="Source Test User",
    )
    db.add(user)
    db.flush()
    return user


def _make_conversation(db, user: User) -> Conversation:
    conversation = Conversation(
        user_id=user.id,
        provider="claude",
        source_type="live_api",
        title="Source test conversation",
        started_at=datetime.now(timezone.utc),
    )
    db.add(conversation)
    db.flush()
    return conversation


def _make_message(db, conversation: Conversation, sequence_index: int = 1) -> Message:
    message = Message(
        conversation_id=conversation.id,
        role="user",
        content="source test message content",
        sequence_index=sequence_index,
        sent_at=datetime.now(timezone.utc),
    )
    db.add(message)
    db.flush()
    return message


def _make_memory(db, user: User) -> Memory:
    now = datetime.now(timezone.utc)
    return create_memory(
        db,
        user_id=user.id,
        type="SKILL",
        content="source test memory",
        confidence=0.5,
        first_observed_at=now,
        last_observed_at=now,
    )


def _cleanup(db, *users: User, memories: list[Memory] | None = None,
             conversations: list[Conversation] | None = None,
             messages: list[Message] | None = None):
    memories = memories or []
    conversations = conversations or []
    messages = messages or []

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
    for msg in messages:
        db.query(Message).filter(Message.id == msg.id).delete()
    for conv in conversations:
        db.query(Conversation).filter(Conversation.id == conv.id).delete()
    for user in users:
        db.query(User).filter(User.id == user.id).delete()
    db.commit()


def test_message_source_with_message_id_succeeds():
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
            user.id,
            memory.id,
            "message",
            0.8,
            datetime.now(timezone.utc),
            message_id=message.id,
        )
        db.commit()

        assert source.message_id == message.id
        assert source.conversation_id == conversation.id
    finally:
        _cleanup(db, user, memories=[memory] if memory else [],
                 conversations=[conversation] if conversation else [],
                 messages=[message] if message else [])
        db.close()


def test_message_source_without_message_id_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemorySource):
            create_memory_source(
                db, user.id, memory.id, "message", 0.8, datetime.now(timezone.utc)
            )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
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
                user.id,
                memory.id,
                "not_a_real_type",
                0.8,
                datetime.now(timezone.utc),
            )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_invalid_extraction_confidence_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemoryConfidence):
            create_memory_source(
                db,
                user.id,
                memory.id,
                "manual_input",
                1.5,
                datetime.now(timezone.utc),
            )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_naive_observed_at_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemoryTemporalRange):
            create_memory_source(
                db, user.id, memory.id, "manual_input", 0.8, datetime.now()
            )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_nonexistent_memory_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        with pytest.raises(MemoryNotFound):
            create_memory_source(
                db,
                user.id,
                uuid.uuid4(),
                "manual_input",
                0.8,
                datetime.now(timezone.utc),
            )
    finally:
        _cleanup(db, user)
        db.close()


def test_nonexistent_message_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            create_memory_source(
                db,
                user.id,
                memory.id,
                "message",
                0.8,
                datetime.now(timezone.utc),
                message_id=uuid.uuid4(),
            )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_nonexistent_conversation_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            create_memory_source(
                db,
                user.id,
                memory.id,
                "manual_input",
                0.8,
                datetime.now(timezone.utc),
                conversation_id=uuid.uuid4(),
            )
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_message_with_mismatched_conversation_id_is_rejected():
    db = SessionLocal()
    user = None
    conversation_a = None
    conversation_b = None
    message = None
    memory = None
    try:
        user = _make_user(db)
        conversation_a = _make_conversation(db, user)
        conversation_b = _make_conversation(db, user)
        message = _make_message(db, conversation_a)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            create_memory_source(
                db,
                user.id,
                memory.id,
                "message",
                0.8,
                datetime.now(timezone.utc),
                message_id=message.id,
                conversation_id=conversation_b.id,
            )
    finally:
        _cleanup(
            db,
            user,
            memories=[memory] if memory else [],
            conversations=[c for c in (conversation_a, conversation_b) if c],
            messages=[message] if message else [],
        )
        db.close()


def test_cross_user_message_is_rejected():
    db = SessionLocal()
    user_a = None
    user_b = None
    conversation_b = None
    message_b = None
    memory_a = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        conversation_b = _make_conversation(db, user_b)
        message_b = _make_message(db, conversation_b)
        memory_a = _make_memory(db, user_a)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            create_memory_source(
                db,
                user_a.id,
                memory_a.id,
                "message",
                0.8,
                datetime.now(timezone.utc),
                message_id=message_b.id,
            )
    finally:
        _cleanup(db, user_a, memories=[memory_a] if memory_a else [])
        _cleanup(
            db,
            user_b,
            conversations=[conversation_b] if conversation_b else [],
            messages=[message_b] if message_b else [],
        )
        db.close()


def test_cross_user_conversation_is_rejected():
    db = SessionLocal()
    user_a = None
    user_b = None
    conversation_b = None
    memory_a = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        conversation_b = _make_conversation(db, user_b)
        memory_a = _make_memory(db, user_a)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            create_memory_source(
                db,
                user_a.id,
                memory_a.id,
                "manual_input",
                0.8,
                datetime.now(timezone.utc),
                conversation_id=conversation_b.id,
            )
    finally:
        _cleanup(db, user_a, memories=[memory_a] if memory_a else [])
        _cleanup(db, user_b, conversations=[conversation_b] if conversation_b else [])
        db.close()


def test_A_user_a_cannot_add_user_b_message_as_source():
    db = SessionLocal()
    user_a = None
    user_b = None
    conversation_b = None
    message_b = None
    memory_a = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        conversation_b = _make_conversation(db, user_b)
        message_b = _make_message(db, conversation_b)
        memory_a = _make_memory(db, user_a)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            create_memory_source(
                db,
                user_a.id,
                memory_a.id,
                "message",
                0.8,
                datetime.now(timezone.utc),
                message_id=message_b.id,
            )
    finally:
        _cleanup(db, user_a, memories=[memory_a] if memory_a else [])
        _cleanup(
            db,
            user_b,
            conversations=[conversation_b] if conversation_b else [],
            messages=[message_b] if message_b else [],
        )
        db.close()


def test_B_user_a_cannot_add_user_b_conversation_as_source():
    db = SessionLocal()
    user_a = None
    user_b = None
    conversation_b = None
    memory_a = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        conversation_b = _make_conversation(db, user_b)
        memory_a = _make_memory(db, user_a)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            create_memory_source(
                db,
                user_a.id,
                memory_a.id,
                "manual_input",
                0.8,
                datetime.now(timezone.utc),
                conversation_id=conversation_b.id,
            )
    finally:
        _cleanup(db, user_a, memories=[memory_a] if memory_a else [])
        _cleanup(db, user_b, conversations=[conversation_b] if conversation_b else [])
        db.close()


def test_C_user_a_cannot_get_user_b_source_by_id():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_b = None
    source_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_b = _make_memory(db, user_b)
        db.commit()

        source_b = create_memory_source(
            db, user_b.id, memory_b.id, "manual_input", 0.8, datetime.now(timezone.utc)
        )
        db.commit()

        with pytest.raises(MemorySourceNotFound):
            get_memory_source_by_id(db, user_a.id, source_b.id)
    finally:
        _cleanup(db, user_a)
        _cleanup(db, user_b, memories=[memory_b] if memory_b else [])
        db.close()


def test_D_user_a_cannot_list_user_b_sources_by_memory_id():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_b = _make_memory(db, user_b)
        db.commit()

        create_memory_source(
            db, user_b.id, memory_b.id, "manual_input", 0.8, datetime.now(timezone.utc)
        )
        db.commit()

        with pytest.raises(MemoryNotFound):
            get_memory_sources(db, user_a.id, memory_b.id)
    finally:
        _cleanup(db, user_a)
        _cleanup(db, user_b, memories=[memory_b] if memory_b else [])
        db.close()


def test_E_user_a_cannot_list_sources_via_user_b_message_id():
    db = SessionLocal()
    user_a = None
    user_b = None
    conversation_b = None
    message_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        conversation_b = _make_conversation(db, user_b)
        message_b = _make_message(db, conversation_b)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            list_memory_sources_for_message(db, user_a.id, message_b.id)
    finally:
        _cleanup(db, user_a)
        _cleanup(
            db,
            user_b,
            conversations=[conversation_b] if conversation_b else [],
            messages=[message_b] if message_b else [],
        )
        db.close()


def test_F_user_a_cannot_list_sources_via_user_b_conversation_id():
    db = SessionLocal()
    user_a = None
    user_b = None
    conversation_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        conversation_b = _make_conversation(db, user_b)
        db.commit()

        with pytest.raises(InvalidMemoryOwnership):
            list_memory_sources_for_conversation(db, user_a.id, conversation_b.id)
    finally:
        _cleanup(db, user_a)
        _cleanup(db, user_b, conversations=[conversation_b] if conversation_b else [])
        db.close()


def test_memory_sources_are_returned_correctly():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        create_memory_source(
            db, user.id, memory.id, "manual_input", 0.8, datetime.now(timezone.utc)
        )
        db.commit()

        results = get_memory_sources(db, user.id, memory.id)
        assert len(results) == 1
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_source_type_filter_works():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        create_memory_source(
            db, user.id, memory.id, "manual_input", 0.8, datetime.now(timezone.utc)
        )
        create_memory_source(
            db, user.id, memory.id, "derived", 0.6, datetime.now(timezone.utc)
        )
        db.commit()

        results = get_memory_sources(db, user.id, memory.id, source_type="derived")
        assert len(results) == 1
        assert results[0].source_type == "derived"
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_source_pagination_works():
    db = SessionLocal()
    user = None
    conversation = None
    messages: list[Message] = []
    memory = None
    try:
        user = _make_user(db)
        conversation = _make_conversation(db, user)
        memory = _make_memory(db, user)
        db.commit()

        now = datetime.now(timezone.utc)
        for i in range(5):
            message = _make_message(db, conversation, sequence_index=i + 1)
            messages.append(message)
            db.commit()
            create_memory_source(
                db,
                user.id,
                memory.id,
                "message",
                0.5,
                now - timedelta(minutes=i),
                message_id=message.id,
            )
            db.commit()

        results = get_memory_sources(db, user.id, memory.id, limit=2)
        assert len(results) == 2
    finally:
        _cleanup(
            db,
            user,
            memories=[memory] if memory else [],
            conversations=[conversation] if conversation else [],
            messages=messages,
        )
        db.close()


def test_source_limit_zero_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemoryPagination):
            get_memory_sources(db, user.id, memory.id, limit=0)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_source_limit_above_max_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemoryPagination):
            get_memory_sources(db, user.id, memory.id, limit=101)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_source_negative_offset_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        with pytest.raises(InvalidMemoryPagination):
            get_memory_sources(db, user.id, memory.id, offset=-1)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_observed_at_desc_sorting_works():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        now = datetime.now(timezone.utc)
        source_old = create_memory_source(
            db, user.id, memory.id, "manual_input", 0.5, now - timedelta(days=2)
        )
        db.commit()
        source_new = create_memory_source(
            db, user.id, memory.id, "derived", 0.5, now
        )
        db.commit()

        results = get_memory_sources(db, user.id, memory.id)
        result_ids = [s.id for s in results]
        assert result_ids.index(source_new.id) < result_ids.index(source_old.id)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_equal_observed_at_tiebreak_by_created_at_desc():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        shared_observed_at = datetime.now(timezone.utc)
        source_first = create_memory_source(
            db, user.id, memory.id, "manual_input", 0.5, shared_observed_at
        )
        db.commit()
        source_second = create_memory_source(
            db, user.id, memory.id, "derived", 0.5, shared_observed_at
        )
        db.commit()

        results = get_memory_sources(db, user.id, memory.id)
        result_ids = [s.id for s in results]
        assert result_ids.index(source_second.id) < result_ids.index(source_first.id)
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_message_to_sources_query_is_correct():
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
            user.id,
            memory.id,
            "message",
            0.8,
            datetime.now(timezone.utc),
            message_id=message.id,
        )
        db.commit()

        results = list_memory_sources_for_message(db, user.id, message.id)
        assert any(s.id == source.id for s in results)
    finally:
        _cleanup(
            db,
            user,
            memories=[memory] if memory else [],
            conversations=[conversation] if conversation else [],
            messages=[message] if message else [],
        )
        db.close()


def test_conversation_to_sources_query_is_correct():
    db = SessionLocal()
    user = None
    conversation = None
    memory = None
    try:
        user = _make_user(db)
        conversation = _make_conversation(db, user)
        memory = _make_memory(db, user)
        db.commit()

        source = create_memory_source(
            db,
            user.id,
            memory.id,
            "manual_input",
            0.8,
            datetime.now(timezone.utc),
            conversation_id=conversation.id,
        )
        db.commit()

        results = list_memory_sources_for_conversation(db, user.id, conversation.id)
        assert any(s.id == source.id for s in results)
    finally:
        _cleanup(
            db,
            user,
            memories=[memory] if memory else [],
            conversations=[conversation] if conversation else [],
        )
        db.close()


def test_source_to_memory_relationship_is_correct():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        source = create_memory_source(
            db, user.id, memory.id, "manual_input", 0.8, datetime.now(timezone.utc)
        )
        db.commit()
        db.refresh(source)

        assert source.memory.id == memory.id
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_memory_can_have_multiple_sources():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        create_memory_source(
            db, user.id, memory.id, "manual_input", 0.5, datetime.now(timezone.utc)
        )
        create_memory_source(
            db, user.id, memory.id, "derived", 0.6, datetime.now(timezone.utc)
        )
        db.commit()

        results = get_memory_sources(db, user.id, memory.id)
        assert len(results) == 2
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


def test_memory_can_have_sources_from_different_messages():
    db = SessionLocal()
    user = None
    conversation = None
    message_a = None
    message_b = None
    memory = None
    try:
        user = _make_user(db)
        conversation = _make_conversation(db, user)
        message_a = _make_message(db, conversation, sequence_index=1)
        message_b = _make_message(db, conversation, sequence_index=2)
        memory = _make_memory(db, user)
        db.commit()

        create_memory_source(
            db,
            user.id,
            memory.id,
            "message",
            0.7,
            datetime.now(timezone.utc),
            message_id=message_a.id,
        )
        create_memory_source(
            db,
            user.id,
            memory.id,
            "message",
            0.8,
            datetime.now(timezone.utc),
            message_id=message_b.id,
        )
        db.commit()

        results = get_memory_sources(db, user.id, memory.id)
        message_ids = {s.message_id for s in results}
        assert message_ids == {message_a.id, message_b.id}
    finally:
        _cleanup(
            db,
            user,
            memories=[memory] if memory else [],
            conversations=[conversation] if conversation else [],
            messages=[m for m in (message_a, message_b) if m],
        )
        db.close()


def test_different_memories_can_use_same_message_as_source():
    db = SessionLocal()
    user = None
    conversation = None
    message = None
    memory_a = None
    memory_b = None
    try:
        user = _make_user(db)
        conversation = _make_conversation(db, user)
        message = _make_message(db, conversation)
        memory_a = _make_memory(db, user)
        memory_b = _make_memory(db, user)
        db.commit()

        create_memory_source(
            db,
            user.id,
            memory_a.id,
            "message",
            0.7,
            datetime.now(timezone.utc),
            message_id=message.id,
        )
        create_memory_source(
            db,
            user.id,
            memory_b.id,
            "message",
            0.8,
            datetime.now(timezone.utc),
            message_id=message.id,
        )
        db.commit()

        results = list_memory_sources_for_message(db, user.id, message.id)
        memory_ids = {s.memory_id for s in results}
        assert memory_ids == {memory_a.id, memory_b.id}
    finally:
        _cleanup(
            db,
            user,
            memories=[memory_a, memory_b] if memory_a else [],
            conversations=[conversation] if conversation else [],
            messages=[message] if message else [],
        )
        db.close()


def test_duplicate_source_is_idempotent():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        observed_at = datetime.now(timezone.utc)
        source_1 = create_memory_source(
            db, user.id, memory.id, "manual_input", 0.5, observed_at
        )
        db.commit()

        source_2 = create_memory_source(
            db, user.id, memory.id, "manual_input", 0.9, observed_at
        )
        db.commit()

        assert source_1.id == source_2.id

        results = get_memory_sources(db, user.id, memory.id)
        assert len(results) == 1
    finally:
        _cleanup(db, user, memories=[memory] if memory else [])
        db.close()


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