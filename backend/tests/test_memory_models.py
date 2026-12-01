import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy.exc import IntegrityError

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


def _make_user(db) -> User:
    unique_suffix = uuid.uuid4().hex[:8]
    user = User(
        email=f"memory_test_{unique_suffix}@axiomcortex.test",
        display_name="Memory Test User",
    )
    db.add(user)
    db.flush()
    return user


def _make_conversation(db, user: User) -> Conversation:
    conversation = Conversation(
        user_id=user.id,
        provider="claude",
        source_type="live_api",
        title="Memory test conversation",
        started_at=datetime.now(timezone.utc),
    )
    db.add(conversation)
    db.flush()
    return conversation


def _make_message(db, conversation: Conversation, sequence_index: int = 1) -> Message:
    message = Message(
        conversation_id=conversation.id,
        role="user",
        content="memory test message content",
        sequence_index=sequence_index,
        sent_at=datetime.now(timezone.utc),
    )
    db.add(message)
    db.flush()
    return message


def _make_memory(db, user: User, confidence: float = 0.8) -> Memory:
    now = datetime.now(timezone.utc)
    memory = Memory(
        user_id=user.id,
        type="SKILL",
        content="Kullanici Unreal Engine ogreniyor.",
        confidence=confidence,
        status="CANDIDATE",
        first_observed_at=now,
        last_observed_at=now,
    )
    db.add(memory)
    db.flush()
    return memory


def _cleanup(db, *, user=None, conversation=None, message=None, memory=None,
             memory_b=None, conflict_group=None):
    """
    Olusturulan test verisini FK bagimliliklarina uygun sirayla
    (once cocuk, sonra ebeveyn) siler.
    """
    if conflict_group is not None:
        db.query(ConflictGroupMember).filter(
            ConflictGroupMember.conflict_group_id == conflict_group.id
        ).delete()
        db.query(ConflictGroup).filter(
            ConflictGroup.id == conflict_group.id
        ).delete()
    if memory is not None:
        db.query(MemoryHistory).filter(
            MemoryHistory.memory_id == memory.id
        ).delete()
        db.query(MemorySource).filter(
            MemorySource.memory_id == memory.id
        ).delete()
    if memory_b is not None:
        db.query(MemoryHistory).filter(
            MemoryHistory.memory_id == memory_b.id
        ).delete()
        db.query(MemorySource).filter(
            MemorySource.memory_id == memory_b.id
        ).delete()
        db.query(Memory).filter(Memory.id == memory_b.id).delete()
    if memory is not None:
        db.query(Memory).filter(Memory.id == memory.id).delete()
    if message is not None:
        db.query(Message).filter(Message.id == message.id).delete()
    if conversation is not None:
        db.query(Conversation).filter(Conversation.id == conversation.id).delete()
    if user is not None:
        db.query(User).filter(User.id == user.id).delete()
    db.commit()


# 1. Memory olusturulabiliyor + 2. Memory -> User relationship
def test_memory_created_and_user_relationship_works():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()
        db.refresh(memory)

        assert memory.id is not None
        assert memory.user_id == user.id
        assert memory.user.id == user.id
    finally:
        _cleanup(db, user=user, memory=memory)
        db.close()


# 16. User -> Memory relationship
def test_user_to_memory_relationship_works():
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
        _cleanup(db, user=user, memory=memory)
        db.close()


# 3. MemorySource -> Memory relationship
# 4. MemorySource -> Message relationship
# 5. MemorySource -> Conversation relationship
def test_memory_source_relationships_work():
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

        source = MemorySource(
            memory_id=memory.id,
            source_type="message",
            message_id=message.id,
            conversation_id=conversation.id,
            extraction_confidence=0.75,
            observed_at=datetime.now(timezone.utc),
        )
        db.add(source)
        db.commit()
        db.refresh(source)

        assert source.memory.id == memory.id
        assert source.message.id == message.id
        assert source.conversation.id == conversation.id
    finally:
        _cleanup(db, user=user, conversation=conversation, message=message, memory=memory)
        db.close()


# 6. MemoryHistory -> Memory relationship
def test_memory_history_relationship_works():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)

        history_entry = MemoryHistory(
            memory_id=memory.id,
            field_changed="status",
            old_value="CANDIDATE",
            new_value="CONFIRMED",
            change_reason="test_confirmation",
        )
        db.add(history_entry)
        db.commit()
        db.refresh(history_entry)

        assert history_entry.memory.id == memory.id
    finally:
        _cleanup(db, user=user, memory=memory)
        db.close()


# 7. ConflictGroup -> User relationship
def test_conflict_group_user_relationship_works():
    db = SessionLocal()
    user = None
    conflict_group = None
    try:
        user = _make_user(db)
        conflict_group = ConflictGroup(user_id=user.id, status="UNRESOLVED")
        db.add(conflict_group)
        db.commit()
        db.refresh(conflict_group)

        assert conflict_group.user.id == user.id
    finally:
        _cleanup(db, user=user, conflict_group=conflict_group)
        db.close()


# 8. ConflictGroupMember -> ConflictGroup relationship
# 9. ConflictGroupMember -> Memory relationship
def test_conflict_group_member_relationships_work():
    db = SessionLocal()
    user = None
    memory = None
    conflict_group = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        conflict_group = ConflictGroup(user_id=user.id, status="UNRESOLVED")
        db.add(conflict_group)
        db.flush()

        member = ConflictGroupMember(
            conflict_group_id=conflict_group.id,
            memory_id=memory.id,
        )
        db.add(member)
        db.commit()
        db.refresh(member)

        assert member.conflict_group.id == conflict_group.id
        assert member.memory.id == memory.id
    finally:
        _cleanup(db, user=user, memory=memory, conflict_group=conflict_group)
        db.close()


# 10. confidence < 0 reddediliyor
def test_memory_confidence_below_zero_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        now = datetime.now(timezone.utc)
        invalid_memory = Memory(
            user_id=user.id,
            type="SKILL",
            content="invalid confidence test",
            confidence=-0.1,
            status="CANDIDATE",
            first_observed_at=now,
            last_observed_at=now,
        )
        db.add(invalid_memory)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
    finally:
        _cleanup(db, user=user)
        db.close()


# 11. confidence > 1 reddediliyor
def test_memory_confidence_above_one_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        now = datetime.now(timezone.utc)
        invalid_memory = Memory(
            user_id=user.id,
            type="SKILL",
            content="invalid confidence test",
            confidence=1.1,
            status="CANDIDATE",
            first_observed_at=now,
            last_observed_at=now,
        )
        db.add(invalid_memory)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
    finally:
        _cleanup(db, user=user)
        db.close()


# 12. extraction_confidence < 0 reddediliyor
def test_memory_source_extraction_confidence_below_zero_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.flush()

        source = MemorySource(
            memory_id=memory.id,
            source_type="manual_input",
            extraction_confidence=-0.1,
            observed_at=datetime.now(timezone.utc),
        )
        db.add(source)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    finally:
        _cleanup(db, user=user, memory=memory)
        db.close()


# 13. extraction_confidence > 1 reddediliyor
def test_memory_source_extraction_confidence_above_one_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.flush()

        source = MemorySource(
            memory_id=memory.id,
            source_type="manual_input",
            extraction_confidence=1.1,
            observed_at=datetime.now(timezone.utc),
        )
        db.add(source)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    finally:
        _cleanup(db, user=user, memory=memory)
        db.close()


# 14. Ayni Memory ayni ConflictGroup'a iki kez eklenemiyor
def test_duplicate_conflict_group_member_is_rejected():
    db = SessionLocal()
    user = None
    memory = None
    conflict_group = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        conflict_group = ConflictGroup(user_id=user.id, status="UNRESOLVED")
        db.add(conflict_group)
        db.flush()

        member_a = ConflictGroupMember(
            conflict_group_id=conflict_group.id, memory_id=memory.id
        )
        db.add(member_a)
        db.commit()

        member_b = ConflictGroupMember(
            conflict_group_id=conflict_group.id, memory_id=memory.id
        )
        db.add(member_b)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    finally:
        _cleanup(db, user=user, memory=memory, conflict_group=conflict_group)
        db.close()


# 15. superseded_by relationship calisiyor
def test_superseded_by_relationship_works():
    db = SessionLocal()
    user = None
    memory_old = None
    memory_new = None
    try:
        user = _make_user(db)
        memory_old = _make_memory(db, user)
        memory_new = _make_memory(db, user)
        db.flush()

        memory_old.status = "SUPERSEDED"
        memory_old.superseded_by_id = memory_new.id
        db.commit()
        db.refresh(memory_old)
        db.refresh(memory_new)

        assert memory_old.superseded_by.id == memory_new.id
        assert any(m.id == memory_old.id for m in memory_new.superseding_memories)
    finally:
        _cleanup(db, user=user, memory=memory_old, memory_b=memory_new)
        db.close()