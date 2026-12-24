import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.core.database import SessionLocal, get_db
from app.core.security import create_access_token
from app.main import app
from app.models import ConflictGroupMember, Memory, MemoryHistory, MemorySource, User
from app.models.memory_lifecycle import MemoryStatus
from app.services.memory_history_service import create_memory_history
from app.services.memory_service import create_memory
from app.services.memory_source_service import create_memory_source

client = TestClient(app)


def _make_user(db) -> User:
    unique_suffix = uuid.uuid4().hex[:8]
    user = User(
        email=f"src_hist_api_test_{unique_suffix}@axiomcortex.test",
        display_name="Source/History API Test User",
    )
    db.add(user)
    db.flush()
    return user


def _make_memory(db, user: User, **overrides) -> Memory:
    now = datetime.now(timezone.utc)
    defaults = dict(
        user_id=user.id,
        type="SKILL",
        content="src/history api test memory",
        confidence=0.6,
        first_observed_at=now,
        last_observed_at=now,
        status=MemoryStatus.CONFIRMED.value,
    )
    defaults.update(overrides)
    return create_memory(db, **defaults)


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
# SOURCES ENDPOINT
# --------------------------------------------------------------------------


def test_owner_can_list_sources():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()
        create_memory_source(
            db, user.id, memory.id, "manual_input", 0.7, datetime.now(timezone.utc)
        )
        db.commit()

        response = client.get(
            f"/memories/{memory.id}/sources", headers=_headers(user)
        )

        assert response.status_code == 200
        body = response.json()
        assert len(body["items"]) == 1
        assert body["items"][0]["source_type"] == "manual_input"
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_another_user_cannot_access_sources():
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
            db, user_b.id, memory_b.id, "manual_input", 0.7, datetime.now(timezone.utc)
        )
        db.commit()

        response = client.get(
            f"/memories/{memory_b.id}/sources", headers=_headers(user_a)
        )

        assert response.status_code == 404
    finally:
        _cleanup(db, (user_a, []), (user_b, [memory_b] if memory_b else []))
        db.close()


def test_sources_missing_memory_returns_404():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        response = client.get(
            f"/memories/{uuid.uuid4()}/sources", headers=_headers(user)
        )

        assert response.status_code == 404
    finally:
        _cleanup(db, (user, []))
        db.close()


def test_empty_source_list_returns_valid_empty_response():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        response = client.get(
            f"/memories/{memory.id}/sources", headers=_headers(user)
        )

        assert response.status_code == 200
        assert response.json()["items"] == []
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_sources_pagination_works():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()
        for i in range(5):
            create_memory_source(
                db,
                user.id,
                memory.id,
                "manual_input" if i % 2 == 0 else "derived",
                0.5,
                datetime.now(timezone.utc),
            )
            db.commit()

        response = client.get(
            f"/memories/{memory.id}/sources",
            params={"limit": 2},
            headers=_headers(user),
        )

        assert len(response.json()["items"]) == 2
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_sources_invalid_memory_uuid_returns_422():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        response = client.get(
            "/memories/not-a-valid-uuid/sources", headers=_headers(user)
        )

        assert response.status_code == 422
    finally:
        _cleanup(db, (user, []))
        db.close()


def test_sources_invalid_limit_returns_422():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        response = client.get(
            f"/memories/{memory.id}/sources",
            params={"limit": 0},
            headers=_headers(user),
        )

        assert response.status_code == 422
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_sources_endpoint_does_not_commit():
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

        def override_get_db():
            yield db

        app.dependency_overrides[get_db] = override_get_db
        try:
            client.get(f"/memories/{memory.id}/sources", headers=_headers(user))
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert commit_mock.call_count == 0
    finally:
        db.commit = original_commit
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_sources_endpoint_does_not_mutate_memory():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        original_status = memory.status
        original_updated_at = memory.updated_at

        client.get(f"/memories/{memory.id}/sources", headers=_headers(user))

        db.refresh(memory)
        assert memory.status == original_status
        assert memory.updated_at == original_updated_at
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


# --------------------------------------------------------------------------
# HISTORY ENDPOINT
# --------------------------------------------------------------------------


def test_owner_can_list_history():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()
        create_memory_history(
            db, user.id, memory.id, "content", "old", "new", "manual_edit"
        )
        db.commit()

        response = client.get(
            f"/memories/{memory.id}/history", headers=_headers(user)
        )

        assert response.status_code == 200
        body = response.json()
        assert len(body["items"]) == 1
        assert body["items"][0]["field_changed"] == "content"
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_another_user_cannot_access_history():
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

        response = client.get(
            f"/memories/{memory_b.id}/history", headers=_headers(user_a)
        )

        assert response.status_code == 404
    finally:
        _cleanup(db, (user_a, []), (user_b, [memory_b] if memory_b else []))
        db.close()


def test_history_missing_memory_returns_404():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        response = client.get(
            f"/memories/{uuid.uuid4()}/history", headers=_headers(user)
        )

        assert response.status_code == 404
    finally:
        _cleanup(db, (user, []))
        db.close()


def test_empty_history_list_returns_valid_empty_response():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        response = client.get(
            f"/memories/{memory.id}/history", headers=_headers(user)
        )

        assert response.status_code == 200
        assert response.json()["items"] == []
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_history_ordering_is_deterministic_newest_first():
    """
    Servis sozlesmesi (TASK 9): changed_at DESC, id DESC - en yeni
    once. Bu test, transition_memory_status uzerinden olusan iki
    history kaydinin bu sirada dondugunu dogrular.
    """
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
        transition_memory_status(db, memory, MemoryStatus.ARCHIVED.value)
        db.commit()

        response = client.get(
            f"/memories/{memory.id}/history", headers=_headers(user)
        )
        items = response.json()["items"]

        assert len(items) == 2
        assert items[0]["new_value"] == "ARCHIVED"
        assert items[1]["new_value"] == "CONFIRMED"
    finally:
        _cleanup(db, (user, [memory] if memory else []))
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

        response = client.get(
            f"/memories/{memory.id}/history",
            params={"limit": 2},
            headers=_headers(user),
        )

        assert len(response.json()["items"]) == 2
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_history_invalid_memory_uuid_returns_422():
    db = SessionLocal()
    user = None
    try:
        user = _make_user(db)
        db.commit()

        response = client.get(
            "/memories/not-a-valid-uuid/history", headers=_headers(user)
        )

        assert response.status_code == 422
    finally:
        _cleanup(db, (user, []))
        db.close()


def test_history_invalid_limit_returns_422():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        response = client.get(
            f"/memories/{memory.id}/history",
            params={"offset": -1},
            headers=_headers(user),
        )

        assert response.status_code == 422
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_history_endpoint_does_not_commit():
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

        def override_get_db():
            yield db

        app.dependency_overrides[get_db] = override_get_db
        try:
            client.get(f"/memories/{memory.id}/history", headers=_headers(user))
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert commit_mock.call_count == 0
    finally:
        db.commit = original_commit
        _cleanup(db, (user, [memory] if memory else []))
        db.close()


def test_history_endpoint_does_not_mutate_memory():
    db = SessionLocal()
    user = None
    memory = None
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        original_status = memory.status
        original_updated_at = memory.updated_at

        client.get(f"/memories/{memory.id}/history", headers=_headers(user))

        db.refresh(memory)
        assert memory.status == original_status
        assert memory.updated_at == original_updated_at
    finally:
        _cleanup(db, (user, [memory] if memory else []))
        db.close()