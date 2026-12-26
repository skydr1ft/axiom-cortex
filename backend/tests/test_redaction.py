"""TASK 23: secrets are masked before raw conversations are stored."""

import time
import uuid

import pytest

from app.core.database import SessionLocal
from app.core.redaction import MASK, redact
from app.models import Conversation, Message, User
from app.services import conversation_service as service

SECRETS = [
    ("my password is hunter2!", "hunter2"),
    ("şifrem 123456 unutma", "123456"),
    ("Parola: kedi-baligi", "kedi-baligi"),
    ('{"api_key": "abcd1234efgh"}', "abcd1234efgh"),
    ("DB_PASSWORD=s3cretpw", "s3cretpw"),
    ('AUTH_SECRET_KEY = "qwertyuiopasdfgh"', "qwertyuiopasdfgh"),
    ("postgresql://app:p4ssw0rd@localhost:5432/db", "p4ssw0rd"),
    ("Authorization: Bearer abcdefghij1234567890XYZ", "abcdefghij1234567890XYZ"),
    ("use sk-abcdefghijklmnopqrstuv please", "abcdefghijklmnop"),
    ("ghp_" + "a1" * 18, "a1a1a1a1"),
    ("AKIA" + "ABCDEFGH12345678", "ABCDEFGH12345678"),
    ("eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.SflKxwRJSMeKKF2QT4", "SflKxwRJ"),
    ("-----BEGIN PRIVATE KEY-----\nMIIEvQIBADAN\n-----END PRIVATE KEY-----", "MIIEvQ"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIEtruncated", "MIIEtruncated"),
    ("pin kodum 4821", "4821"),
]


@pytest.mark.parametrize("text,secret", SECRETS)
def test_secret_is_masked(text, secret):
    result = redact(text)
    assert MASK in result and secret not in result
    assert redact(result) == result  # stable


@pytest.mark.parametrize("text", [
    "The password is required for this form",
    "Şifre sıfırlama sayfası açılmıyor",
    "My password manager is Bitwarden",
    "User likes pineapple on pizza",
    "Token: the basic unit of a language model",
    "See https://example.com/docs?page=2",
    "The secret of good bread is slow proofing",
])
def test_ordinary_text_is_unchanged(text):
    assert redact(text) == text


@pytest.mark.parametrize("text", [
    "a" * 100_000, "eyJ" * 33_000, "eyJ-" * 25_000, "password " * 11_000,
    "x://a:" * 16_000, "-----BEGIN PRIVATE KEY-----" * 3_700, "A_TOKEN" * 14_000,
# Short ids: pytest puts the id in an environment variable (32767 max on Windows).
], ids=["letters", "jwt_run", "jwt_dashes", "label", "url", "private_key", "env_name"])
def test_large_hostile_input_stays_fast(text):
    start = time.perf_counter()
    redact(text)
    assert time.perf_counter() - start < 3


def test_stored_conversation_contains_no_secret():
    with SessionLocal() as db:
        user = User(email=f"redact_{uuid.uuid4().hex[:8]}@axiomcortex.test")
        db.add(user)
        db.commit()
        try:
            conversation, _ = service.create_conversation(
                db, user.id, provider="chatgpt", title="password: hunter22")
            service.add_messages(db, user.id, conversation.id, [
                {"role": "user", "content": "my password is hunter2!"}])
            db.commit()
            assert conversation.title == f"password: {MASK}"
            stored = db.query(Message.content).filter(
                Message.conversation_id == conversation.id).scalar()
            assert stored == f"my password is {MASK}"
        finally:
            db.rollback()
            db.query(Conversation).filter(Conversation.user_id == user.id).delete()
            db.query(User).filter(User.id == user.id).delete()
            db.commit()