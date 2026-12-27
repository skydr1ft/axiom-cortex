"""TASK 25: confidence rules and time-bound memories."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.models import Conversation, Memory, MemoryHistory, MemorySource, User
from mcp_server.client import AxiomClient
from mcp_server.credentials import CredentialStore
from mcp_server.search import search_memory
from tests.mcp_fakes import MemoryBackend

http = TestClient(app)
PASSWORD = "Correct-Horse-9"
PLAN = {"changes_on": "2020-09-01", "then_content": "User finished high school"}


@pytest.fixture
def users():
    made = []

    def make():
        email = f"evolve_{uuid.uuid4().hex[:8]}@axiomcortex.test"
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


def post(u, path, body=None, expect=(200, 201)):
    r = http.post(path, json=body, headers=u["h"])
    assert r.status_code in expect, r.text
    return r.json()


def remember(u, content="User started high school", **extra):
    return post(u, "/memories", {"content": content, **extra})["memory"]["id"]


def confirm(u, mid):
    post(u, f"/memories/{mid}/confirm")


def row(mid):
    with SessionLocal() as db:
        return db.get(Memory, uuid.UUID(mid))


def extract(u, text, content, expect=201, **extra):
    cid = post(u, "/conversations", {"provider": "claude"})["id"]
    added = post(u, f"/conversations/{cid}/messages",
                 {"messages": [{"role": "user", "content": text}]})["added"]
    return post(u, f"/conversations/{cid}/memory-candidates",
                {"content": content, "message_ids": [added[0]["id"]], **extra},
                expect=(expect,))


def results(u, query="high school"):
    return search_memory(u["mcp"], query)["results"]


def test_confirmation_raises_confidence_and_is_recorded(users):
    u = users()
    mid = remember(u)
    assert row(mid).confidence == 0.8
    confirm(u, mid)
    assert row(mid).confidence == 0.95
    with SessionLocal() as db:
        h = db.query(MemoryHistory).filter(MemoryHistory.memory_id == uuid.UUID(mid),
                                           MemoryHistory.field_changed == "confidence").one()
        assert (h.old_value, h.new_value, h.change_reason) == ("0.8", "0.95", "user_confirmed")


def test_repetition_in_another_conversation_adds_evidence(users):
    u = users()
    first = extract(u, "I play chess a lot", "User plays chess")
    mid = first["memory"]["id"]
    again = extract(u, "played chess again today", "User plays chess")
    assert again["memory"]["id"] == mid and "Already known" in again["message"]
    assert row(mid).confidence == 0.7
    extract(u, "played chess again today", "User plays chess", expect=409)  # copied chat
    assert row(mid).confidence == 0.7
    for i in range(5):
        extract(u, f"chess night {i}", "User plays chess")
    assert row(mid).confidence == 0.99


def test_first_conversation_after_remember_does_not_raise_the_score(users):
    u = users()
    mid = remember(u, "User plays chess")
    extract(u, "remember that I play chess", "User plays chess")
    assert row(mid).confidence == 0.8


def test_due_plan_replaces_the_memory_with_an_estimate(users):
    u = users()
    mid = remember(u, **PLAN)
    confirm(u, mid)
    [result] = results(u)
    assert (result["content"], result["estimated"], result["confidence"]) == (
        "User finished high school", True, 0.5)
    assert result["sources"][0]["type"] == "derived"
    assert row(mid).status == "SUPERSEDED"
    assert post(u, "/memory-maintenance")["updated"] == 0  # only once

    confirm(u, result["id"])
    [result] = results(u)
    assert result["confidence"] == 0.95 and "estimated" not in result


def test_future_date_changes_nothing(users):
    u = users()
    mid = remember(u, changes_on="2999-01-01", then_content="User finished high school")
    confirm(u, mid)
    assert [r["content"] for r in results(u)] == ["User started high school"]


def test_plan_needs_confirmation_of_the_original(users):
    u = users()
    mid = remember(u, **PLAN)
    assert post(u, "/memory-maintenance")["updated"] == 0
    assert row(mid).status == "CANDIDATE"


def test_the_users_word_wins_over_the_plan(users):
    u = users()
    mid = remember(u, **PLAN)
    confirm(u, mid)
    new = post(u, f"/memories/{mid}/update-proposals",
               {"proposed_content": "User left high school"})["memory"]["id"]
    assert post(u, "/memory-maintenance")["updated"] == 0  # correction pending
    confirm(u, new)
    assert post(u, "/memory-maintenance")["updated"] == 0
    assert [r["content"] for r in results(u)] == ["User left high school"]


def test_plans_of_other_users_are_untouched(users):
    owner, other = users(), users()
    mid = remember(owner, **PLAN)
    confirm(owner, mid)
    assert post(other, "/memory-maintenance")["updated"] == 0
    assert row(mid).status == "CONFIRMED"
    assert http.post("/memory-maintenance").status_code == 401
