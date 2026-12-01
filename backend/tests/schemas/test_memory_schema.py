import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from app.core.database import SessionLocal
from app.models import ConflictGroupMember, Memory, MemoryHistory, MemorySource, User
from app.models.memory_lifecycle import MemoryStatus, MemoryType
from app.schemas.memory import MemoryListResponse, MemoryResponse
from app.services.memory_service import create_memory


def _make_user(db) -> User:
    unique_suffix = uuid.uuid4().hex[:8]
    user = User(
        email=f"schema_test_{unique_suffix}@axiomcortex.test",
        display_name="Schema Test User",
    )
    db.add(user)
    db.flush()
    return user


def _make_memory(db, user: User, **overrides) -> Memory:
    now = datetime.now(timezone.utc)
    defaults = dict(
        user_id=user.id,
        type="SKILL",
        content="schema test memory",
        confidence=0.75,
        first_observed_at=now,
        last_observed_at=now,
        status=MemoryStatus.CONFIRMED.value,
    )
    defaults.update(overrides)
    return create_memory(db, **defaults)


def _cleanup(db, user: User, memories: list[Memory] | None = None):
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
    db.query(User).filter(User.id == user.id).delete()
    db.commit()


# --------------------------------------------------------------------------
# 1-2. ORM -> SCHEMA DONUSUMU VE ALAN UYUMU
# --------------------------------------------------------------------------


def test_orm_instance_converts_to_response_schema():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        schema = MemoryResponse.model_validate(memory)

        assert schema.id == memory.id
        assert schema.user_id == memory.user_id
        assert schema.content == memory.content
    finally:
        _cleanup(db, user, [memory] if memory else [])
        db.close()


def test_schema_fields_match_real_model_fields():
    """
    Schema'nin tanimladigi alan isimlerinin, Memory modelinin gercek
    skaler kolonlariyla (iliskiler haric) birebir eslesmesini dogrular.
    """
    expected_fields = {
        "id",
        "user_id",
        "type",
        "content",
        "structured_data",
        "confidence",
        "status",
        "first_observed_at",
        "last_observed_at",
        "last_confirmed_at",
        "superseded_by_id",
        "created_at",
        "updated_at",
    }
    assert set(MemoryResponse.model_fields.keys()) == expected_fields


# --------------------------------------------------------------------------
# 3-4. UUID / DATETIME ALANLARI
# --------------------------------------------------------------------------


def test_uuid_fields_are_correct_type():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        schema = MemoryResponse.model_validate(memory)

        assert isinstance(schema.id, uuid.UUID)
        assert isinstance(schema.user_id, uuid.UUID)
    finally:
        _cleanup(db, user, [memory] if memory else [])
        db.close()


def test_datetime_fields_are_correct_type():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        schema = MemoryResponse.model_validate(memory)

        assert isinstance(schema.created_at, datetime)
        assert isinstance(schema.updated_at, datetime)
        assert isinstance(schema.first_observed_at, datetime)
        assert isinstance(schema.last_observed_at, datetime)
        assert schema.created_at.tzinfo is not None
    finally:
        _cleanup(db, user, [memory] if memory else [])
        db.close()


# --------------------------------------------------------------------------
# 5. ENUM ALANLARI
# --------------------------------------------------------------------------


def test_enum_fields_use_domain_enums_and_validate():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(
            db, user, type="PROJECT", status=MemoryStatus.CANDIDATE.value
        )
        db.commit()

        schema = MemoryResponse.model_validate(memory)

        assert schema.type == MemoryType.PROJECT
        assert schema.status == MemoryStatus.CANDIDATE
    finally:
        _cleanup(db, user, [memory] if memory else [])
        db.close()


def test_invalid_enum_value_is_rejected():
    valid_kwargs = dict(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        type="SKILL",
        content="x",
        confidence=0.5,
        status="CONFIRMED",
        first_observed_at=datetime.now(timezone.utc),
        last_observed_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    with pytest.raises(ValidationError):
        MemoryResponse(**{**valid_kwargs, "type": "NOT_A_REAL_TYPE"})

    with pytest.raises(ValidationError):
        MemoryResponse(**{**valid_kwargs, "status": "NOT_A_REAL_STATUS"})


# --------------------------------------------------------------------------
# 6. NULLABLE ALANLAR
# --------------------------------------------------------------------------


def test_nullable_fields_accept_none():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()
        db.refresh(memory)

        # varsayilan olusturulan memory'de bunlar None olmali
        assert memory.last_confirmed_at is None
        assert memory.superseded_by_id is None
        assert memory.structured_data is None

        schema = MemoryResponse.model_validate(memory)

        assert schema.last_confirmed_at is None
        assert schema.superseded_by_id is None
        assert schema.structured_data is None
    finally:
        _cleanup(db, user, [memory] if memory else [])
        db.close()


def test_nullable_fields_accept_values_when_present():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(
            db, user, structured_data={"technology": "Python", "level": "beginner"}
        )
        db.commit()

        schema = MemoryResponse.model_validate(memory)

        assert schema.structured_data == {
            "technology": "Python",
            "level": "beginner",
        }
    finally:
        _cleanup(db, user, [memory] if memory else [])
        db.close()


# --------------------------------------------------------------------------
# 7-8. ORM DONUSUMU + INTERNAL ALAN SIZINTISI YOK
# --------------------------------------------------------------------------


def test_from_attributes_conversion_works():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        # model_config'te from_attributes=True olmadan bu satir
        # basarisiz olurdu (ORM nesnesi bir dict degil).
        schema = MemoryResponse.model_validate(memory)
        assert schema is not None
    finally:
        _cleanup(db, user, [memory] if memory else [])
        db.close()


def test_schema_does_not_expose_relationship_attributes():
    """
    Schema alan kumesinin, Memory modelinin iliski (relationship)
    isimlerinden (sources, history, user, superseded_by,
    superseding_memories, conflict_group_members) HICBIRINI
    icermedigini dogrular.
    """
    relationship_names = {
        "sources",
        "history",
        "user",
        "superseded_by",
        "superseding_memories",
        "conflict_group_members",
    }
    schema_fields = set(MemoryResponse.model_fields.keys())
    assert schema_fields.isdisjoint(relationship_names)


# --------------------------------------------------------------------------
# 9-10. READ-ONLY / DEGISTIRMEME DAVRANISI
# --------------------------------------------------------------------------


def test_schema_creation_does_not_write_to_database():
    db = SessionLocal()
    user = None
    memory = None
    original_commit = db.commit
    original_flush = db.flush
    original_add = db.add
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        commit_mock = MagicMock()
        flush_mock = MagicMock()
        add_mock = MagicMock()
        db.commit = commit_mock
        db.flush = flush_mock
        db.add = add_mock

        MemoryResponse.model_validate(memory)

        assert commit_mock.call_count == 0
        assert flush_mock.call_count == 0
        assert add_mock.call_count == 0
    finally:
        db.commit = original_commit
        db.flush = original_flush
        db.add = original_add
        _cleanup(db, user, [memory] if memory else [])
        db.close()


def test_schema_creation_does_not_modify_memory():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        original_status = memory.status
        original_confidence = memory.confidence
        original_updated_at = memory.updated_at

        MemoryResponse.model_validate(memory)

        assert memory.status == original_status
        assert memory.confidence == original_confidence
        assert memory.updated_at == original_updated_at
    finally:
        _cleanup(db, user, [memory] if memory else [])
        db.close()


# --------------------------------------------------------------------------
# 11. LISTE RESPONSE SCHEMA
# --------------------------------------------------------------------------


def test_list_response_with_empty_items():
    list_schema = MemoryListResponse(items=[], limit=50, offset=0)
    assert list_schema.items == []
    assert list_schema.total is None


def test_list_response_with_multiple_memories():
    db = SessionLocal()
    user = None
    memories = []
    try:
        user = _make_user(db)
        memories.append(_make_memory(db, user, content="first"))
        memories.append(_make_memory(db, user, content="second"))
        db.commit()

        items = [MemoryResponse.model_validate(m) for m in memories]
        list_schema = MemoryListResponse(items=items, limit=50, offset=0, total=2)

        assert len(list_schema.items) == 2
        assert list_schema.total == 2
        assert list_schema.limit == 50
        assert list_schema.offset == 0
    finally:
        _cleanup(db, user, memories)
        db.close()


# --------------------------------------------------------------------------
# 12. GECERSIZ / EKSIK ZORUNLU ALANLAR REDDEDILIYOR
# --------------------------------------------------------------------------


def test_missing_required_field_is_rejected():
    with pytest.raises(ValidationError):
        MemoryResponse(
            id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            type="SKILL",
            # content eksik - zorunlu alan
            confidence=0.5,
            status="CONFIRMED",
            first_observed_at=datetime.now(timezone.utc),
            last_observed_at=datetime.now(timezone.utc),
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )


def test_confidence_out_of_range_is_rejected():
    valid_kwargs = dict(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        type="SKILL",
        content="x",
        status="CONFIRMED",
        first_observed_at=datetime.now(timezone.utc),
        last_observed_at=datetime.now(timezone.utc),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    with pytest.raises(ValidationError):
        MemoryResponse(**{**valid_kwargs, "confidence": -0.1})

    with pytest.raises(ValidationError):
        MemoryResponse(**{**valid_kwargs, "confidence": 1.1})