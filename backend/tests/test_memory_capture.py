"""TASK 22: capture and review, through the real API, MCP tools and test DB."""

import uuid

import anyio
import pytest
from fastapi.testclient import TestClient
from mcp import Client

from app.core.database import SessionLocal
from app.main import app
from app.models import ConflictGroup, Memory, MemoryHistory, MemorySource, User
from app.services import memory_capture_service as capture
from mcp_server.client import AxiomClient
from mcp_server.credentials import CredentialStore
from mcp_server.search import search_memory
from mcp_server.server import build_server
from tests.mcp_fakes import MemoryBackend

http = TestClient(app)
PASSWORD = "Correct-Horse-9"


@pytest.fixture
def users():
    made = []

    def make():
        email = f"capture_{uuid.uuid4().hex[:8]}@axiomcortex.test"
        r = http.post("/auth/register", json={"email": email, "password": PASSWORD})
        assert r.status_code == 201
        token = http.post("/auth/login", json={"email": email, "password": PASSWORD}).json()
        mcp = AxiomClient(http, CredentialStore("t", backend=MemoryBackend()))
        mcp.login(email, PASSWORD)
        user = {
            "id": uuid.UUID(r.json()["id"]),
            "h": {"Authorization": f"Bearer {token['access_token']}"},
            "mcp": mcp,
        }
        made.append(user)
        return user

    yield make
    with SessionLocal() as db:
        ids = [u["id"] for u in made]
        mids = [r[0] for r in db.query(Memory.id).filter(Memory.user_id.in_(ids))]
        db.query(ConflictGroup).filter(ConflictGroup.user_id.in_(ids)).delete(
            synchronize_session=False)
        for model in (MemorySource, MemoryHistory):
            db.query(model).filter(model.memory_id.in_(mids)).delete(synchronize_session=False)
        db.query(Memory).filter(Memory.id.in_(mids)).delete(synchronize_session=False)
        db.query(User).filter(User.id.in_(ids)).delete(synchronize_session=False)
        db.commit()


def create(u, content="User writes Rust daily", **body):
    r = http.post("/memories", json={"content": content, **body}, headers=u["h"])
    assert r.status_code == 201, r.text
    return r.json()["memory"]["id"]


def act(u, mid, action, **body):
    return http.post(f"/memories/{mid}/{action}", json=body or None, headers=u["h"])


def confirmed(u, content="User writes Rust daily"):
    mid = create(u, content)
    assert act(u, mid, "confirm").status_code == 200
    return mid


def propose(u, mid, content):
    r = act(u, mid, "update-proposals", proposed_content=content)
    assert r.status_code == 201, r.text
    return r.json()["memory"]["id"]


def found(u, query="rust"):
    return {r["content"] for r in search_memory(u["mcp"], query)["results"]}


def status(mid):
    with SessionLocal() as db:
        return db.get(Memory, uuid.UUID(mid)).status


def history(mid):
    with SessionLocal() as db:
        rows = db.query(MemoryHistory).filter(MemoryHistory.memory_id == uuid.UUID(mid))
        return {(h.field_changed, h.new_value) for h in rows}


def candidates(u):
    return http.get("/memory-candidates", headers=u["h"]).json()["items"]


def test_candidate_is_not_searchable_until_confirmed(users):
    u = users()
    mid = create(u, category="SKILL", context="for code help",
                 provider="claude", capture_method="mcp")
    assert found(u) == set()
    [item] = candidates(u)
    assert (item["memory"]["id"], item["memory"]["type"], item["context"],
            item["provider"], item["capture_method"]) == (
            mid, "SKILL", "for code help", "claude", "mcp")
    with SessionLocal() as db:
        source = db.query(MemorySource).filter(MemorySource.memory_id == uuid.UUID(mid)).one()
        assert (source.source_type, source.message_id, source.conversation_id) == (
            "manual_input", None, None)

    assert act(u, mid, "confirm").status_code == 200
    assert found(u) == {"User writes Rust daily"}
    assert candidates(u) == []
    assert ("status", "CONFIRMED") in history(mid)


def test_rejected_candidate_is_never_retrieved(users):
    u = users()
    mid = create(u)
    assert act(u, mid, "reject").status_code == 200
    assert found(u) == set() and candidates(u) == []
    assert status(mid) == "ARCHIVED"
    assert ("review_decision", "rejected") in history(mid)
    assert act(u, mid, "confirm").status_code == 409
    assert act(u, mid, "reject").status_code == 409


def test_update_changes_nothing_until_confirmed_then_supersedes(users):
    u = users()
    old = confirmed(u)
    new = propose(u, old, "User writes Rust and Go daily")
    assert status(old) == "CONFIRMED" and found(u) == {"User writes Rust daily"}
    assert candidates(u)[0]["replaces"]["id"] == old
    before = history(old)

    assert act(u, new, "confirm").status_code == 200
    assert found(u) == {"User writes Rust and Go daily"}
    assert status(old) == "SUPERSEDED"
    assert before <= history(old)
    assert ("superseded_by_id", new) in history(old)


def test_competing_proposals_need_an_explicit_choice(users):
    u = users()
    old = confirmed(u)
    a = propose(u, old, "User writes Rust weekly")
    b = propose(u, old, "User writes Rust rarely")
    assert {tuple(c["conflicts_with"]) for c in candidates(u)} == {(a,), (b,)}

    refused = act(u, a, "confirm")
    assert refused.status_code == 409 and b in refused.json()["detail"]
    assert status(old) == "CONFIRMED" and status(a) == "CANDIDATE"

    assert act(u, a, "confirm", resolve_conflict=True).status_code == 200
    assert (status(old), status(a), status(b)) == ("SUPERSEDED", "CONFIRMED", "ARCHIVED")
    with SessionLocal() as db:
        group = db.query(ConflictGroup).filter(ConflictGroup.user_id == u["id"]).one()
        assert group.status == "RESOLVED_BY_USER" and group.resolved_at is not None


def test_rejecting_one_competitor_dismisses_the_conflict(users):
    u = users()
    old = confirmed(u)
    a = propose(u, old, "User writes Rust weekly")
    b = propose(u, old, "User writes Rust rarely")
    assert act(u, b, "reject").status_code == 200
    assert candidates(u)[0]["conflicts_with"] == []
    assert act(u, a, "confirm").status_code == 200


def test_different_facts_are_hints_not_conflicts(users):
    u = users()
    confirmed(u, "User likes Rust")
    create(u, "User likes Python")
    [item] = candidates(u)
    assert item["conflicts_with"] == []
    assert [m["content"] for m in item["related"]] == ["User likes Rust"]


def test_forget_archives_and_cancels_pending_corrections(users):
    u = users()
    mid = confirmed(u)
    pending = propose(u, mid, "User writes Rust weekly")
    r = act(u, mid, "forget")
    assert r.status_code == 200 and "NOT permanently erased" in r.json()["message"]
    assert found(u) == set() and candidates(u) == []
    assert status(mid) == status(pending) == "ARCHIVED"
    assert ("review_decision", "forgotten") in history(mid)
    assert act(u, mid, "forget").status_code == 409
    assert act(u, mid, "update-proposals", proposed_content="x").status_code == 409


def test_other_users_cannot_see_or_change_memories(users):
    owner, other = users(), users()
    candidate = create(owner, "User owns a Rust candidate")
    mid = confirmed(owner)
    assert candidates(other) == []
    for target, action, body in [
        (candidate, "confirm", {}), (candidate, "reject", {}), (mid, "forget", {}),
        (mid, "update-proposals", {"proposed_content": "hijack"}),
    ]:
        assert act(other, target, action, **body).status_code == 404
    assert (status(candidate), status(mid)) == ("CANDIDATE", "CONFIRMED")


def test_writes_require_authentication_and_reject_user_id(users):
    u = users()
    assert http.post("/memories", json={"content": "x"}).status_code == 401
    r = http.post("/memories", json={"content": "x", "user_id": str(u["id"])}, headers=u["h"])
    assert r.status_code == 422


@pytest.mark.parametrize("body", [
    {"content": ""}, {"content": "   "}, {"content": "x" * 1001}, {"content": 5},
    {"content": "ok", "category": "NOPE"},
    {"content": "my password is hunter2!"}, {"content": "şifrem 123456"},
    {"content": "key sk-abcdefghijklmnopqrstuv"}, {"content": "ok", "context": "api_key=abcd1234"},
])
def test_invalid_or_secret_content_is_not_stored(users, body):
    u = users()
    assert http.post("/memories", json=body, headers=u["h"]).status_code == 422
    assert candidates(u) == []


@pytest.mark.parametrize("content", [
    "User thinks pineapple is great on pizza",
    "The user's password manager is Bitwarden",
    "The secret of the user's bread is slow proofing",
])
def test_ordinary_sentences_are_not_mistaken_for_secrets(users, content):
    create(users(), content)


def test_duplicates_are_refused(users):
    u = users()
    create(u, "User writes Rust daily")
    r = http.post("/memories", json={"content": "  user writes   RUST daily "}, headers=u["h"])
    assert r.status_code == 409


def test_failed_confirmation_rolls_back_completely(users, monkeypatch):
    u = users()
    old = confirmed(u)
    new = propose(u, old, "User writes Rust weekly")
    before = (history(old), history(new))

    def boom(*args, **kwargs):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(capture, "supersede_memory", boom)
    with pytest.raises(RuntimeError):
        act(u, new, "confirm")
    assert (status(old), status(new)) == ("CONFIRMED", "CANDIDATE")
    assert (history(old), history(new)) == before


def test_full_workflow_through_the_mcp_tools(users):
    u = users()
    server = build_server(lambda: u["mcp"])

    def call(name, **arguments):
        async def go():
            async with Client(server) as mcp:
                return await mcp.call_tool(name, arguments)
        return anyio.run(go)

    mid = call("create_memory", content="User prefers Rust",
               category="PREFERENCE").structured_content["memory"]["id"]
    assert call("list_memory_candidates").structured_content["items"][0]["provider"] == "claude"
    assert call("confirm_memory", memory_id=mid).structured_content["memory"]["status"] == "CONFIRMED"
    new = call("propose_memory_update", memory_id=mid,
               proposed_content="User prefers Zig over Rust").structured_content["memory"]["id"]
    assert not call("confirm_memory", memory_id=new).is_error
    assert call("search_memory", query="rust").structured_content["results"][0]["id"] == new
    assert not call("forget_memory", memory_id=new).is_error
    assert call("search_memory", query="rust").structured_content["count"] == 0
    again = call("reject_memory", memory_id=new)
    assert again.is_error and "Only candidates" in again.content[0].text
    assert call("confirm_memory", memory_id=str(uuid.uuid4())).content[0].text.endswith(
        "Memory not found")