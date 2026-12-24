import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.core.database import SessionLocal, get_db
from app.main import app
from app.models import ConflictGroupMember, Memory, MemoryHistory, MemorySource, User
from app.models.memory_lifecycle import MemoryStatus
from app.services.memory_service import create_memory
from app.core.security import create_access_token

client = TestClient(app)


def _make_user(db) -> User:
    unique_suffix = uuid.uuid4().hex[:8]
    user = User(
        email=f"api_test_{unique_suffix}@axiomcortex.test",
        display_name="API Test User",
    )
    db.add(user)
    db.flush()
    return user


def _make_memory(
    db,
    user: User,
    *,
    content: str = "default api test content",
    type: str = "SKILL",
    status: str = MemoryStatus.CONFIRMED.value,
    confidence: float = 0.6,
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


def _cleanup(db, *users_with_memories: tuple[User, list[Memory]]):
    for user, memories in users_with_memories:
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


def _headers(user: User) -> dict:
    token, _ = create_access_token(user.id)
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------------------
# 1-2. DETAIL ENDPOINT
# --------------------------------------------------------------------------


def test_get_memory_detail_returns_success_response():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        response = client.get(f"/memories/{memory.id}", headers=_headers(user))

        assert response.status_code == 200
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_get_memory_detail_response_fields_match_memory():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(
            db, user, content="Rust ogreniyor", type="SKILL", confidence=0.77
        )
        db.commit()

        response = client.get(f"/memories/{memory.id}", headers=_headers(user))
        body = response.json()

        assert body["id"] == str(memory.id)
        assert body["user_id"] == str(user.id)
        assert body["content"] == "Rust ogreniyor"
        assert body["type"] == "SKILL"
        assert body["confidence"] == 0.77
        assert body["status"] == MemoryStatus.CONFIRMED.value
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


# --------------------------------------------------------------------------
# 3-4. LIST ENDPOINT
# --------------------------------------------------------------------------


def test_list_memories_returns_success_response():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        response = client.get("/memories", headers=_headers(user))

        assert response.status_code == 200
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_list_response_contains_items_limit_offset():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        response = client.get(
            "/memories", params={"limit": 10, "offset": 0}, headers=_headers(user)
        )
        body = response.json()

        assert "items" in body
        assert body["limit"] == 10
        assert body["offset"] == 0
        assert any(item["id"] == str(memory.id) for item in body["items"])
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


# --------------------------------------------------------------------------
# 5-6. USER ISOLATION
# --------------------------------------------------------------------------


def test_cross_user_memory_id_returns_404():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_b = _make_memory(db, user_b)
        db.commit()

        response = client.get(f"/memories/{memory_b.id}", headers=_headers(user_a))

        assert response.status_code == 404
    finally:
        _cleanup(
            db,
            (user_a, []),
            (user_b, [memory_b] if memory_b else []),
        )
        db.close()


def test_user_only_sees_own_memories_in_list():
    db = SessionLocal()
    user_a = None
    user_b = None
    memory_a = None
    memory_b = None
    try:
        user_a = _make_user(db)
        user_b = _make_user(db)
        memory_a = _make_memory(db, user_a, content="user a content")
        memory_b = _make_memory(db, user_b, content="user b content")
        db.commit()

        response = client.get("/memories", headers=_headers(user_a))
        body = response.json()
        ids = {item["id"] for item in body["items"]}

        assert str(memory_a.id) in ids
        assert str(memory_b.id) not in ids
    finally:
        _cleanup(
            db,
            (user_a, [memory_a] if memory_a else []),
            (user_b, [memory_b] if memory_b else []),
        )
        db.close()


# --------------------------------------------------------------------------
# 7-10. FILTRELER
# --------------------------------------------------------------------------


def test_q_filter_works():
    db = SessionLocal()
    user = None
    memory_match = None
    memory_other = None
    try:
        user = _make_user(db)
        memory_match = _make_memory(db, user, content="Python ogreniyor")
        memory_other = _make_memory(db, user, content="Basketbol oynuyor")
        db.commit()

        response = client.get(
            "/memories", params={"q": "python"}, headers=_headers(user)
        )
        ids = {item["id"] for item in response.json()["items"]}

        assert str(memory_match.id) in ids
        assert str(memory_other.id) not in ids
    finally:
        _cleanup(
            db, (user, [m for m in (memory_match, memory_other) if m])
        )
        db.close()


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

        response = client.get(
            "/memories",
            params={"status": MemoryStatus.CONFIRMED.value},
            headers=_headers(user),
        )
        ids = {item["id"] for item in response.json()["items"]}

        assert str(memory_confirmed.id) in ids
        assert str(memory_candidate.id) not in ids
    finally:
        _cleanup(
            db, (user, [m for m in (memory_confirmed, memory_candidate) if m])
        )
        db.close()


def test_type_filter_works():
    db = SessionLocal()
    user = None
    memory_skill = None
    memory_project = None
    try:
        user = _make_user(db)
        memory_skill = _make_memory(db, user, type="SKILL")
        memory_project = _make_memory(db, user, type="PROJECT")
        db.commit()

        response = client.get(
            "/memories", params={"type": "PROJECT"}, headers=_headers(user)
        )
        ids = {item["id"] for item in response.json()["items"]}

        assert str(memory_project.id) in ids
        assert str(memory_skill.id) not in ids
    finally:
        _cleanup(db, (user, [m for m in (memory_skill, memory_project) if m]))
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

        response = client.get(
            "/memories", params={"min_confidence": 0.5}, headers=_headers(user)
        )
        ids = {item["id"] for item in response.json()["items"]}

        assert str(memory_high.id) in ids
        assert str(memory_low.id) not in ids
    finally:
        _cleanup(db, (user, [m for m in (memory_low, memory_high) if m]))
        db.close()


# --------------------------------------------------------------------------
# 11-12. PAGINATION
# --------------------------------------------------------------------------


def test_limit_works():
    db = SessionLocal()
    user = None
    memories = []
    try:
        user = _make_user(db)
        for i in range(5):
            memories.append(_make_memory(db, user, content=f"memory {i}"))
        db.commit()

        response = client.get(
            "/memories", params={"limit": 2}, headers=_headers(user)
        )

        assert len(response.json()["items"]) == 2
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

        page_1 = client.get(
            "/memories", params={"limit": 2, "offset": 0}, headers=_headers(user)
        ).json()["items"]
        page_2 = client.get(
            "/memories", params={"limit": 2, "offset": 2}, headers=_headers(user)
        ).json()["items"]

        page_1_ids = {item["id"] for item in page_1}
        page_2_ids = {item["id"] for item in page_2}
        assert page_1_ids.isdisjoint(page_2_ids)
    finally:
        _cleanup(db, (user, memories))
        db.close()


def test_negative_offset_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        response = client.get(
            "/memories", params={"offset": -1}, headers=_headers(user)
        )

        assert response.status_code == 422
    finally:
        _cleanup(db, (user, []))
        db.close()


def test_limit_zero_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        response = client.get(
            "/memories", params={"limit": 0}, headers=_headers(user)
        )

        assert response.status_code == 422
    finally:
        _cleanup(db, (user, []))
        db.close()


# --------------------------------------------------------------------------
# 13-14. GECERSIZ UUID / ENUM
# --------------------------------------------------------------------------


def test_invalid_uuid_path_param_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        response = client.get("/memories/not-a-valid-uuid", headers=_headers(user))

        assert response.status_code == 422
    finally:
        _cleanup(db, (user, []))
        db.close()


def test_invalid_status_enum_value_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        response = client.get(
            "/memories",
            params={"status": "NOT_A_REAL_STATUS"},
            headers=_headers(user),
        )

        assert response.status_code == 422
    finally:
        _cleanup(db, (user, []))
        db.close()


def test_invalid_type_enum_value_is_rejected():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        response = client.get(
            "/memories", params={"type": "NOT_A_REAL_TYPE"}, headers=_headers(user)
        )

        assert response.status_code == 422
    finally:
        _cleanup(db, (user, []))
        db.close()


# --------------------------------------------------------------------------
# 15. HEALTH REGRESYON
# --------------------------------------------------------------------------


def test_health_endpoint_still_works():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "Axiom Cortex"}


# --------------------------------------------------------------------------
# 16-17. MUTATION / TRANSACTION GARANTILERI
# --------------------------------------------------------------------------


def test_get_memory_detail_does_not_modify_memory():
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

        client.get(f"/memories/{memory.id}", headers=_headers(user))

        db.refresh(memory)
        assert memory.status == original_status
        assert memory.confidence == original_confidence
        assert memory.updated_at == original_updated_at
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_no_commit_flush_add_during_get_requests():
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

        def override_get_db():
            yield db

        app.dependency_overrides[get_db] = override_get_db
        try:
            client.get(f"/memories/{memory.id}", headers=_headers(user))
            client.get("/memories", headers=_headers(user))
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert commit_mock.call_count == 0
        assert flush_mock.call_count == 0
        assert add_mock.call_count == 0
    finally:
        db.commit = original_commit
        db.flush = original_flush
        db.add = original_add
        _cleanup(db, (user, [memory] if memory else []))
        db.close()