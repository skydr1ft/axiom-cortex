"""TASK 23: storing and reading conversations through the real API."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.models import Conversation, User

http = TestClient(app)
PASSWORD = "Correct-Horse-9"


@pytest.fixture
def users():
    made = []

    def make():
        email = f"conv_{uuid.uuid4().hex[:8]}@axiomcortex.test"
        r = http.post("/auth/register", json={"email": email, "password": PASSWORD})
        assert r.status_code == 201
        token = http.post("/auth/login", json={"email": email, "password": PASSWORD}).json()
        made.append(uuid.UUID(r.json()["id"]))
        return {"Authorization": f"Bearer {token['access_token']}"}

    yield make
    with SessionLocal() as db:
        db.query(Conversation).filter(Conversation.user_id.in_(made)).delete(
            synchronize_session=False)  # messages go with them
        db.query(User).filter(User.id.in_(made)).delete(synchronize_session=False)
        db.commit()


def create(h, **body):
    return http.post("/conversations", json={"provider": "chatgpt", **body}, headers=h)


def add(h, cid, *messages):
    return http.post(f"/conversations/{cid}/messages", json={"messages": list(messages)},
                     headers=h)


def msg(content, **extra):
    return {"role": "user", "content": content, **extra}


def stored(h, cid, **params):
    r = http.get(f"/conversations/{cid}/messages", headers=h, params=params)
    return [(m["sequence_index"], m["content"]) for m in r.json()["items"]]


def test_store_and_read_back_in_order(users):
    h = users()
    r = create(h, title="Trip", started_at="2026-12-01T10:00:00+03:00")
    assert r.status_code == 201
    cid = r.json()["id"]
    assert add(h, cid, msg("first"), msg("  second\n", role="assistant")).status_code == 201
    assert add(h, cid, msg("third")).status_code == 201
    assert stored(h, cid) == [(0, "first"), (1, "  second\n"), (2, "third")]
    assert stored(h, cid, limit=1, offset=1) == [(1, "  second\n")]
    assert http.get(f"/conversations/{cid}", headers=h).json()["title"] == "Trip"


def test_importing_twice_does_not_duplicate(users):
    h = users()
    first = create(h, provider_conversation_id="abc")
    again = create(h, provider_conversation_id="abc", title="ignored")
    assert (first.status_code, again.status_code) == (201, 200)
    cid = first.json()["id"]
    assert again.json()["id"] == cid
    batch = [msg("a", provider_message_id="1"), msg("b", provider_message_id="2")]
    add(h, cid, *batch)
    result = add(h, cid, *batch, msg("c", provider_message_id="3"),
                 msg("c", provider_message_id="3")).json()
    assert result["skipped"] == 3 and len(result["added"]) == 1
    assert [c for _, c in stored(h, cid)] == ["a", "b", "c"]
    assert len(http.get("/conversations", headers=h).json()["items"]) == 1


def test_most_recently_updated_is_listed_first(users):
    h = users()
    old, new = create(h).json()["id"], create(h).json()["id"]
    add(h, old, msg("bump"))
    ids = [c["id"] for c in http.get("/conversations", headers=h).json()["items"]]
    assert ids == [old, new]


def test_other_users_cannot_reach_a_conversation(users):
    owner, other = users(), users()
    cid = create(owner, provider_conversation_id="abc").json()["id"]
    add(owner, cid, msg("private"))
    assert http.get(f"/conversations/{cid}", headers=other).status_code == 404
    assert http.get(f"/conversations/{cid}/messages", headers=other).status_code == 404
    assert add(other, cid, msg("intrusion")).status_code == 404
    assert http.get("/conversations", headers=other).json()["items"] == []
    mine = create(other, provider_conversation_id="abc")
    assert mine.status_code == 201 and mine.json()["id"] != cid
    assert stored(owner, cid) == [(0, "private")]


@pytest.mark.parametrize("message", [
    {"role": "robot", "content": "x"}, msg(""), msg("   "), msg("a\x00b"),
    msg("x" * 100_001), msg("x", sent_at="2026-01-01T00:00:00"), msg("x", sequence_index=5),
])
def test_bad_messages_are_rejected_and_nothing_is_stored(users, message):
    h = users()
    cid = create(h).json()["id"]
    assert add(h, cid, msg("fine"), message).status_code == 422
    assert stored(h, cid) == []


def test_authentication_and_user_id_rules(users):
    h = users()
    assert http.get("/conversations").status_code == 401
    assert create(h, user_id=str(uuid.uuid4())).status_code == 422
    assert add(h, str(uuid.uuid4()), msg("x")).status_code == 404
    assert http.post(f"/conversations/{create(h).json()['id']}/messages",
                     json={"messages": [msg("x")] * 201}, headers=h).status_code == 422