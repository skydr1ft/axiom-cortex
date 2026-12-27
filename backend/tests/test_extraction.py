"""TASK 24: extracting memory candidates from stored conversations."""

import uuid

import anyio
import pytest
from fastapi.testclient import TestClient
from mcp import Client

from app.core.database import SessionLocal
from app.main import app
from app.models import Conversation, Memory, MemoryHistory, MemorySource, User
from mcp_server.client import AxiomClient
from mcp_server.credentials import CredentialStore
from mcp_server.server import build_server
from tests.mcp_fakes import MemoryBackend

http = TestClient(app)
PASSWORD = "Correct-Horse-9"


@pytest.fixture
def users():
    made = []

    def make():
        email = f"extract_{uuid.uuid4().hex[:8]}@axiomcortex.test"
        r = http.post("/auth/register", json={"email": email, "password": PASSWORD})
        assert r.status_code == 201
        token = http.post("/auth/login", json={"email": email, "password": PASSWORD}).json()
        mcp = AxiomClient(http, CredentialStore("t", backend=MemoryBackend()))
        mcp.login(email, PASSWORD)
        made.append(uuid.UUID(r.json()["id"]))
        return {"h": {"Authorization": f"Bearer {token['access_token']}"}, "mcp": mcp}

    yield make
    with SessionLocal() as db:
        mids = [r[0] for r in db.query(Memory.id).filter(Memory.user_id.in_(made))]
        for model in (MemorySource, MemoryHistory):
            db.query(model).filter(model.memory_id.in_(mids)).delete(synchronize_session=False)
        db.query(Memory).filter(Memory.id.in_(mids)).delete(synchronize_session=False)
        db.query(Conversation).filter(Conversation.user_id.in_(made)).delete(
            synchronize_session=False)
        db.query(User).filter(User.id.in_(made)).delete(synchronize_session=False)
        db.commit()


def chat(u, *texts):
    cid = http.post("/conversations", json={"provider": "claude"}, headers=u["h"]).json()["id"]
    r = http.post(f"/conversations/{cid}/messages", headers=u["h"],
                  json={"messages": [{"role": "user", "content": t} for t in texts]})
    return cid, [m["id"] for m in r.json()["added"]]


def propose(u, cid, ids, content="User is learning Japanese"):
    return http.post(f"/conversations/{cid}/memory-candidates", headers=u["h"],
                     json={"content": content, "message_ids": ids})


def candidates(u):
    return http.get("/memory-candidates", headers=u["h"]).json()["items"]


def test_candidate_points_at_the_real_messages(users):
    u = users()
    cid, ids = chat(u, "I started learning Japanese", "An hour every day")
    r = propose(u, cid, ids)
    assert r.status_code == 201, r.text
    assert r.json()["memory"]["status"] == "CANDIDATE"
    with SessionLocal() as db:
        sources = db.query(MemorySource).filter(
            MemorySource.memory_id == uuid.UUID(r.json()["memory"]["id"])).all()
        assert {str(s.message_id) for s in sources} == set(ids)
        assert {(s.source_type, str(s.conversation_id)) for s in sources} == {("message", cid)}
    assert propose(u, cid, ids).status_code == 409  # duplicate
    mid = r.json()["memory"]["id"]
    assert http.post(f"/memories/{mid}/confirm", headers=u["h"]).status_code == 200


def test_messages_from_elsewhere_are_refused(users):
    u, other = users(), users()
    cid, ids = chat(u, "mine")
    _, more_ids = chat(u, "my other chat")
    other_cid, other_ids = chat(other, "theirs")
    assert propose(u, cid, more_ids).status_code == 409
    assert propose(u, cid, other_ids).status_code == 409
    assert propose(u, cid, ids + [str(uuid.uuid4())]).status_code == 409
    assert propose(u, other_cid, other_ids).status_code == 404
    assert propose(other, cid, ids).status_code == 404
    assert candidates(u) == [] and candidates(other) == []


def test_secrets_and_empty_sources_are_rejected(users):
    u = users()
    cid, ids = chat(u, "hello")
    assert propose(u, cid, ids, "my password is hunter2!").status_code == 422
    assert propose(u, cid, []).status_code == 422
    assert candidates(u) == []


def test_extraction_through_the_mcp_tools(users):
    u = users()
    server = build_server(lambda: u["mcp"])

    def call(name, **arguments):
        async def go():
            async with Client(server) as mcp:
                return await mcp.call_tool(name, arguments)
        result = anyio.run(go)
        assert not result.is_error, result.content[0].text
        return result.structured_content

    long = "x" * 9000
    saved = call("save_conversation", title="Chat", messages=[
        {"role": "user", "content": "I live in Izmir. password: hunter22"},
        {"role": "assistant", "content": long},
        {"role": "user", "content": long}, {"role": "user", "content": long},
    ])
    assert saved["saved_messages"] == 4
    cid = saved["conversation_id"]
    assert call("list_conversations")["items"][0]["id"] == cid

    first = call("read_conversation", conversation_id=cid)
    assert "hunter22" not in first["messages"][0]["content"]
    assert first["messages"][1]["truncated"] and first["next_offset"] == 3
    rest = call("read_conversation", conversation_id=cid, offset=first["next_offset"])
    assert len(rest["messages"]) == 1 and rest["next_offset"] is None

    call("propose_memory_from_conversation", conversation_id=cid,
         content="User lives in Izmir", message_ids=[first["messages"][0]["id"]])
    [item] = candidates(u)
    assert (item["provider"], item["capture_method"]) == ("claude", "mcp")