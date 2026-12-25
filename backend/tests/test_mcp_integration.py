"""
MCP client + search_memory against the REAL backend app and the isolated
test database (guarded by tests/conftest.py). Only the OS credential store
is replaced by an in-memory fake.
"""

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.models import Memory, MemoryHistory, MemorySource, User
from app.services.memory_service import create_memory
from app.services.memory_source_service import create_memory_source
from mcp_server.client import AxiomClient
from mcp_server.credentials import CredentialStore
from mcp_server.errors import NotLoggedInError
from mcp_server.search import search_memory
from tests.mcp_fakes import MemoryBackend

PASSWORD = "Correct-Horse-9"


def _add(db, user_id, content, status="CONFIRMED"):
    now = datetime.now(timezone.utc)
    memory = create_memory(
        db, user_id=user_id, type="SKILL", content=content, confidence=0.8,
        first_observed_at=now, last_observed_at=now, status=status,
    )
    create_memory_source(db, user_id, memory.id, "manual_input", 0.9, now)


@pytest.fixture
def two_users():
    """(client, user_id, backend) for two logged-in users."""
    http = TestClient(app)
    users = []
    for name in ("owner", "stranger"):
        email = f"mcp_{name}_{uuid.uuid4().hex[:8]}@axiomcortex.test"
        response = http.post("/auth/register", json={"email": email, "password": PASSWORD})
        assert response.status_code == 201
        backend = MemoryBackend()
        client = AxiomClient(http, CredentialStore("test", backend=backend))
        client.login(email, PASSWORD)
        users.append((client, uuid.UUID(response.json()["id"]), backend))
    yield users

    db = SessionLocal()
    try:
        ids = [user_id for _, user_id, _ in users]
        memory_ids = [r[0] for r in db.query(Memory.id).filter(Memory.user_id.in_(ids))]
        for model in (MemorySource, MemoryHistory):
            db.query(model).filter(model.memory_id.in_(memory_ids)).delete(
                synchronize_session=False
            )
        db.query(Memory).filter(Memory.id.in_(memory_ids)).delete(synchronize_session=False)
        db.query(User).filter(User.id.in_(ids)).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def test_search_is_isolated_per_user_and_only_confirmed(two_users):
    (owner, owner_id, _), (stranger, stranger_id, _) = two_users
    db = SessionLocal()
    try:
        _add(db, owner_id, "Owner writes Rust services")
        _add(db, owner_id, "Owner maybe likes Rust games", status="CANDIDATE")
        _add(db, stranger_id, "Stranger collects Rust coins")
        db.commit()
    finally:
        db.close()

    mine = search_memory(owner, "rust")
    theirs = search_memory(stranger, "rust")

    assert [r["content"] for r in mine["results"]] == ["Owner writes Rust services"]
    assert mine["results"][0]["sources"][0]["type"] == "manual_input"
    assert [r["content"] for r in theirs["results"]] == ["Stranger collects Rust coins"]


def test_rotation_and_logout_against_the_real_auth_api(two_users):
    (owner, _, backend), _ = two_users
    before = list(backend.data.values())[0]
    owner._expires_at = 0  # force a refresh
    search_memory(owner, "anything")
    assert list(backend.data.values())[0] != before

    assert owner.logout() is True
    assert backend.data == {}
    with pytest.raises(NotLoggedInError):
        search_memory(owner, "anything")