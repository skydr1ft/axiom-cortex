"""TASK 26: flagging contradictions and letting the user decide."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.database import SessionLocal
from app.main import app
from app.models import ConflictGroup, Memory, MemoryHistory, MemorySource, User

http = TestClient(app)
PASSWORD = "Correct-Horse-9"


@pytest.fixture
def users():
    made = []

    def make():
        email = f"conflict_{uuid.uuid4().hex[:8]}@axiomcortex.test"
        r = http.post("/auth/register", json={"email": email, "password": PASSWORD})
        assert r.status_code == 201
        token = http.post("/auth/login", json={"email": email, "password": PASSWORD}).json()
        made.append(uuid.UUID(r.json()["id"]))
        return {"Authorization": f"Bearer {token['access_token']}"}

    yield make
    with SessionLocal() as db:
        mids = [r[0] for r in db.query(Memory.id).filter(Memory.user_id.in_(made))]
        db.query(ConflictGroup).filter(ConflictGroup.user_id.in_(made)).delete(
            synchronize_session=False)
        for model in (MemorySource, MemoryHistory):
            db.query(model).filter(model.memory_id.in_(mids)).delete(synchronize_session=False)
        db.query(Memory).filter(Memory.id.in_(mids)).delete(synchronize_session=False)
        db.query(User).filter(User.id.in_(made)).delete(synchronize_session=False)
        db.commit()


def create(h, content, **extra):
    r = http.post("/memories", json={"content": content, **extra}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def confirm(h, mid, **body):
    return http.post(f"/memories/{mid}/confirm", json=body or None, headers=h)


def old_memory(h, **extra):
    mid = create(h, "Kullanıcı liseye başladı", **extra)["memory"]["id"]
    assert confirm(h, mid).status_code == 200
    return mid


def flag(h, candidate, memory, expect=200):
    r = http.post(f"/memories/{candidate}/conflicts", json={"memory_id": memory}, headers=h)
    assert r.status_code == expect, r.text


def status(mid):
    with SessionLocal() as db:
        return db.get(Memory, uuid.UUID(mid)).status


def maintain(h):
    return http.post("/memory-maintenance", headers=h).json()["updated"]


def test_related_hint_survives_turkish_suffixes(users):
    h = users()
    old = old_memory(h)
    created = create(h, "Kullanıcı liseyi bıraktı")
    assert [m["id"] for m in created["related_confirmed"]] == [old]


def test_confirming_a_flagged_candidate_replaces_the_old_memory(users):
    h = users()
    old = old_memory(h)
    new = create(h, "Kullanıcı liseyi bıraktı")["memory"]["id"]
    flag(h, new, old)
    assert status(old) == "CONFIRMED"
    [item] = http.get("/memory-candidates", headers=h).json()["items"]
    assert item["replaces"]["id"] == old
    assert confirm(h, new).status_code == 200
    assert (status(old), status(new)) == ("SUPERSEDED", "CONFIRMED")


def test_keep_both_leaves_the_old_memory(users):
    h = users()
    old = old_memory(h)
    new = create(h, "Kullanıcı lisede basketbol oynuyor")["memory"]["id"]
    flag(h, new, old)
    assert confirm(h, new, keep_both=True).status_code == 200
    assert (status(old), status(new)) == ("CONFIRMED", "CONFIRMED")


def test_pending_conflict_holds_the_time_plan(users):
    h = users()
    old = old_memory(h, changes_on="2020-09-01", then_content="Kullanıcı liseyi bitirdi")
    new = create(h, "Kullanıcı liseyi bıraktı")["memory"]["id"]
    flag(h, new, old)
    assert maintain(h) == 0
    http.post(f"/memories/{new}/reject", headers=h)
    assert maintain(h) == 1  # rejected: the plan applies again


def test_two_flagged_candidates_need_a_choice(users):
    h = users()
    old = old_memory(h)
    a = create(h, "Kullanıcı liseyi bıraktı")["memory"]["id"]
    b = create(h, "Kullanıcı liseyi dondurdu")["memory"]["id"]
    flag(h, a, old)
    flag(h, b, old)
    assert confirm(h, a).status_code == 409
    assert confirm(h, a, resolve_conflict=True).status_code == 200
    assert (status(old), status(b)) == ("SUPERSEDED", "ARCHIVED")


def test_invalid_and_foreign_flags_are_refused(users):
    h, other = users(), users()
    old = old_memory(h)
    new = create(h, "Kullanıcı liseyi bıraktı")["memory"]["id"]
    theirs = create(other, "Başka biri")["memory"]["id"]
    flag(h, new, new, expect=409)
    flag(h, old, new, expect=409)
    flag(other, new, old, expect=404)
    flag(other, theirs, old, expect=404)
    flag(h, theirs, old, expect=404)
    assert status(old) == "CONFIRMED"
