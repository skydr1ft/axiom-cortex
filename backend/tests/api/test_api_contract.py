import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.core.database import SessionLocal, get_db
from app.main import app
from app.models import ConflictGroupMember, Memory, MemoryHistory, MemorySource, User
from app.models.memory_lifecycle import MemoryStatus
from app.services.memory_service import create_memory
from app.services.memory_source_service import create_memory_source

client = TestClient(app)

MEMORY_ID_ROUTES = [
    "/memories/{memory_id}",
    "/memories/{memory_id}/sources",
    "/memories/{memory_id}/history",
]
ALL_MEMORY_ROUTES = ["/memories"] + MEMORY_ID_ROUTES


def _make_user(db) -> User:
    unique_suffix = uuid.uuid4().hex[:8]
    user = User(
        email=f"contract_test_{unique_suffix}@axiomcortex.test",
        display_name="Contract Test User",
    )
    db.add(user)
    db.flush()
    return user


def _make_memory(db, user: User, **overrides) -> Memory:
    now = datetime.now(timezone.utc)
    defaults = dict(
        user_id=user.id,
        type="SKILL",
        content="contract test memory",
        confidence=0.5,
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


def _headers(user_id: uuid.UUID) -> dict:
    return {"X-User-Id": str(user_id)}


# --------------------------------------------------------------------------
# OPENAPI SCHEMA VERIFICATION
# --------------------------------------------------------------------------


def test_openapi_includes_all_four_memory_routes():
    schema = app.openapi()
    for route in ALL_MEMORY_ROUTES:
        assert route in schema["paths"], f"{route} missing from OpenAPI schema"
        assert "get" in schema["paths"][route]


def test_openapi_list_memories_query_parameters_documented():
    schema = app.openapi()
    params = schema["paths"]["/memories"]["get"].get("parameters", [])
    param_names = {p["name"] for p in params}

    assert {"q", "status", "type", "min_confidence", "limit", "offset"}.issubset(
        param_names
    )


def test_openapi_x_user_id_header_required_on_all_endpoints():
    schema = app.openapi()
    for route in ALL_MEMORY_ROUTES:
        params = schema["paths"][route]["get"].get("parameters", [])
        header_params = [
            p for p in params if p["name"] == "X-User-Id" and p["in"] == "header"
        ]
        assert len(header_params) == 1, f"{route} missing X-User-Id header param"
        assert header_params[0]["required"] is True


def test_openapi_404_response_declared_for_memory_id_endpoints():
    schema = app.openapi()
    for route in MEMORY_ID_ROUTES:
        responses = schema["paths"][route]["get"]["responses"]
        assert "404" in responses, f"{route} does not declare 404 in OpenAPI"


def test_openapi_response_models_referenced():
    schema = app.openapi()

    def _schema_ref(route: str) -> str:
        content = schema["paths"][route]["get"]["responses"]["200"]["content"]
        return str(content["application/json"]["schema"])

    assert "MemoryResponse" in _schema_ref("/memories/{memory_id}")
    assert "MemoryListResponse" in _schema_ref("/memories")
    assert "MemorySourceListResponse" in _schema_ref("/memories/{memory_id}/sources")
    assert "MemoryHistoryListResponse" in _schema_ref("/memories/{memory_id}/history")


# --------------------------------------------------------------------------
# CURRENT-USER DEPENDENCY ENFORCEMENT
# --------------------------------------------------------------------------


def test_missing_x_user_id_header_returns_422():
    response = client.get("/memories")
    assert response.status_code == 422


# --------------------------------------------------------------------------
# PAGINATION UPPER BOUND (gercek eksik kapsam - onceki task'larda yoktu)
# --------------------------------------------------------------------------


def test_limit_upper_bound_rejected_for_memories_list():
    response = client.get(
        "/memories", params={"limit": 101}, headers=_headers(uuid.uuid4())
    )
    assert response.status_code == 422


def test_limit_upper_bound_rejected_for_sources():
    response = client.get(
        f"/memories/{uuid.uuid4()}/sources",
        params={"limit": 101},
        headers=_headers(uuid.uuid4()),
    )
    assert response.status_code == 422


def test_limit_upper_bound_rejected_for_history():
    response = client.get(
        f"/memories/{uuid.uuid4()}/history",
        params={"limit": 101},
        headers=_headers(uuid.uuid4()),
    )
    assert response.status_code == 422


# --------------------------------------------------------------------------
# INVALID CONFIDENCE (gercek eksik kapsam - API seviyesinde yoktu)
# --------------------------------------------------------------------------


def test_invalid_min_confidence_returns_422():
    response = client.get(
        "/memories",
        params={"min_confidence": -0.5},
        headers=_headers(uuid.uuid4()),
    )
    assert response.status_code == 422


# --------------------------------------------------------------------------
# READ-ONLY GARANTISI: FLUSH/ADD (sources/history icin daha once yalnizca
# commit test edilmisti, TASK 15'te flush/add ayri test edilmemisti)
# --------------------------------------------------------------------------


def test_sources_endpoint_does_not_flush_or_add():
    db = SessionLocal()
    user = None
    memory = None
    original_flush = db.flush
    original_add = db.add
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()
        create_memory_source(
            db, user.id, memory.id, "manual_input", 0.6, datetime.now(timezone.utc)
        )
        db.commit()

        flush_mock = MagicMock()
        add_mock = MagicMock()
        db.flush = flush_mock
        db.add = add_mock

        def override_get_db():
            yield db

        app.dependency_overrides[get_db] = override_get_db
        try:
            client.get(f"/memories/{memory.id}/sources", headers=_headers(user.id))
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert flush_mock.call_count == 0
        assert add_mock.call_count == 0
    finally:
        db.flush = original_flush
        db.add = original_add
        _cleanup(db, user, [memory] if memory else [])
        db.close()


def test_history_endpoint_does_not_flush_or_add():
    db = SessionLocal()
    user = None
    memory = None
    original_flush = db.flush
    original_add = db.add
    try:
        user = _make_user(db)
        memory = _make_memory(db, user)
        db.commit()

        flush_mock = MagicMock()
        add_mock = MagicMock()
        db.flush = flush_mock
        db.add = add_mock

        def override_get_db():
            yield db

        app.dependency_overrides[get_db] = override_get_db
        try:
            client.get(f"/memories/{memory.id}/history", headers=_headers(user.id))
        finally:
            app.dependency_overrides.pop(get_db, None)

        assert flush_mock.call_count == 0
        assert add_mock.call_count == 0
    finally:
        db.flush = original_flush
        db.add = original_add
        _cleanup(db, user, [memory] if memory else [])
        db.close()