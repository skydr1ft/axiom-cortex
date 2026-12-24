import base64
import hashlib
import json
import time
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.auth_settings import AuthSettings, get_auth_settings
from app.core.database import SessionLocal
from app.core.security import hash_password, hash_refresh_token, verify_password
from app.main import app
from app.models import Memory, RefreshToken, User
from app.services.memory_service import create_memory

client = TestClient(app)

PASSWORD = "Correct-Horse-9"


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


@pytest.fixture
def new_account():
    """Registers users through the real API and removes them afterwards."""
    emails: list[str] = []

    def _create(prefix: str = "auth", email: str | None = None, password: str = PASSWORD) -> dict:
        email = email or f"{prefix}_{uuid.uuid4().hex[:8]}@axiomcortex.test"
        emails.append(email)
        response = client.post(
            "/auth/register", json={"email": email, "password": password}
        )
        assert response.status_code == 201, response.text
        profile = response.json()
        return {
            "email": profile["email"],
            "id": uuid.UUID(profile["id"]),
            "password": password,
            "profile": profile,
        }

    yield _create

    db = SessionLocal()
    try:
        normalized = [e.strip().lower() for e in emails]
        ids = [
            row[0]
            for row in db.query(User.id).filter(User.email.in_(normalized)).all()
        ]
        if ids:
            db.query(Memory).filter(Memory.user_id.in_(ids)).delete(
                synchronize_session=False
            )
            db.query(User).filter(User.id.in_(ids)).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _login(email: str, password: str = PASSWORD):
    return client.post("/auth/login", json={"email": email, "password": password})


def _tokens(account: dict) -> dict:
    response = _login(account["email"], account["password"])
    assert response.status_code == 200, response.text
    return response.json()


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _refresh(token: str):
    return client.post("/auth/refresh", json={"refresh_token": token})


def _set_active(email: str, value: bool) -> None:
    db = SessionLocal()
    try:
        db.query(User).filter(User.email == email.strip().lower()).update(
            {"is_active": value}
        )
        db.commit()
    finally:
        db.close()


def _claims(user_id, **overrides) -> dict:
    now = int(time.time())
    claims = {
        "sub": str(user_id),
        "iss": "axiom-cortex",
        "type": "access",
        "iat": now,
        "exp": now + 600,
        "jti": uuid.uuid4().hex,
    }
    claims.update(overrides)
    return claims


def _encode(claims: dict, key: str | None = None, algorithm: str = "HS256") -> str:
    return jwt.encode(
        claims, key or get_auth_settings().secret_key, algorithm=algorithm
    )


def _b64(data: dict) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _assert_rejected(token: str) -> None:
    for path in ("/auth/me", "/memories"):
        response = client.get(path, headers=_bearer(token))
        assert response.status_code == 401, f"{path} accepted a bad token"


# --------------------------------------------------------------------------
# Registration
# --------------------------------------------------------------------------


def test_register_returns_safe_profile(new_account):
    account = new_account()
    profile = account["profile"]

    assert set(profile) == {"id", "email", "display_name", "is_active", "created_at"}
    assert profile["is_active"] is True
    assert "password" not in json.dumps(profile).lower()


def test_register_normalizes_email_to_lowercase(new_account):
    mixed = f"MiXed_{uuid.uuid4().hex[:8]}@AxiomCortex.TEST"
    account = new_account(email=mixed)

    assert account["email"] == mixed.lower()


def test_register_duplicate_email_returns_409_case_insensitive(new_account):
    account = new_account()

    for variant in (account["email"], account["email"].upper()):
        response = client.post(
            "/auth/register", json={"email": variant, "password": PASSWORD}
        )
        assert response.status_code == 409


def test_register_short_password_is_rejected_without_echo():
    rejected_input = "Sh0rt-pw"
    response = client.post(
        "/auth/register",
        json={"email": "short@axiomcortex.test", "password": rejected_input},
    )

    assert response.status_code == 422
    assert rejected_input not in response.text


def test_register_invalid_email_is_rejected():
    response = client.post(
        "/auth/register", json={"email": "not-an-email", "password": PASSWORD}
    )
    assert response.status_code == 422


# --------------------------------------------------------------------------
# Password hashing
# --------------------------------------------------------------------------


def test_password_is_stored_as_argon2id_hash(new_account):
    account = new_account()
    db = SessionLocal()
    try:
        stored = (
            db.query(User.hashed_password).filter(User.id == account["id"]).scalar()
        )
    finally:
        db.close()

    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored


def test_hash_password_uses_argon2id_with_unique_salts():
    first = hash_password(PASSWORD)
    second = hash_password(PASSWORD)

    assert first.startswith("$argon2id$")
    assert first != second
    assert PASSWORD not in first
    assert verify_password(PASSWORD, first) is True
    assert verify_password("Wrong-Password-1", first) is False


def test_verify_password_without_valid_hash_is_false():
    assert verify_password(PASSWORD, None) is False
    assert verify_password(PASSWORD, "not-a-valid-hash") is False


# --------------------------------------------------------------------------
# Login
# --------------------------------------------------------------------------


def test_login_returns_bearer_tokens(new_account):
    account = new_account()
    body = _tokens(account)

    assert set(body) == {"access_token", "refresh_token", "token_type", "expires_in"}
    assert body["token_type"] == "bearer"
    me = client.get("/auth/me", headers=_bearer(body["access_token"]))
    assert me.status_code == 200


def test_login_response_is_not_cacheable(new_account):
    account = new_account()
    response = _login(account["email"])

    assert response.headers["cache-control"] == "no-store"


def test_login_failures_are_indistinguishable(new_account):
    account = new_account()
    wrong_password = _login(account["email"], "Wrong-Password-1")
    unknown_user = _login(f"nobody_{uuid.uuid4().hex[:8]}@axiomcortex.test")

    assert wrong_password.status_code == 401
    assert unknown_user.status_code == 401
    assert wrong_password.json() == unknown_user.json()
    assert wrong_password.headers["www-authenticate"] == "Bearer"


def test_login_email_is_case_insensitive(new_account):
    account = new_account()

    assert _login(account["email"].upper()).status_code == 200


def test_login_rejects_inactive_user(new_account):
    account = new_account()
    _set_active(account["email"], False)

    assert _login(account["email"]).status_code == 401


# --------------------------------------------------------------------------
# Access tokens
# --------------------------------------------------------------------------


def test_access_token_has_configured_lifetime(new_account):
    account = new_account()
    body = _tokens(account)
    settings = get_auth_settings()

    claims = jwt.decode(
        body["access_token"],
        settings.secret_key,
        algorithms=["HS256"],
        issuer="axiom-cortex",
    )
    expected = settings.access_token_ttl_minutes * 60
    assert claims["exp"] - claims["iat"] == expected
    assert body["expires_in"] == expected


def test_refresh_token_is_stored_only_as_hash(new_account):
    account = new_account()
    raw = _tokens(account)["refresh_token"]

    assert "token" not in RefreshToken.__table__.columns
    db = SessionLocal()
    try:
        rows = db.query(RefreshToken).filter(RefreshToken.user_id == account["id"]).all()
    finally:
        db.close()

    assert len(rows) == 1
    assert rows[0].token_hash == hashlib.sha256(raw.encode()).hexdigest()
    assert raw not in {rows[0].token_hash, str(rows[0].family_id), str(rows[0].user_id)}


def test_me_returns_profile_of_token_owner(new_account):
    account = new_account()
    token = _tokens(account)["access_token"]
    response = client.get("/auth/me", headers=_bearer(token))

    assert response.status_code == 200
    assert response.json()["email"] == account["email"]
    assert "hashed_password" not in response.json()


def test_me_without_token_returns_401():
    response = client.get("/auth/me")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_expired_access_token_is_rejected(new_account):
    account = new_account()
    _assert_rejected(_encode(_claims(account["id"], exp=int(time.time()) - 60)))


def test_access_token_signed_with_other_key_is_rejected(new_account):
    account = new_account()
    _assert_rejected(_encode(_claims(account["id"]), key="k" * 64))


def test_alg_none_token_is_rejected(new_account):
    account = new_account()
    unsigned = f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64(_claims(account['id']))}."

    _assert_rejected(unsigned)


def test_other_hmac_algorithm_is_rejected(new_account):
    account = new_account()
    _assert_rejected(_encode(_claims(account["id"]), algorithm="HS512"))


def test_token_for_unknown_user_is_rejected():
    _assert_rejected(_encode(_claims(uuid.uuid4())))


def test_refresh_token_is_not_accepted_as_access_token(new_account):
    account = new_account()
    _assert_rejected(_tokens(account)["refresh_token"])


def test_wrong_token_type_claim_is_rejected(new_account):
    account = new_account()
    _assert_rejected(_encode(_claims(account["id"], type="refresh")))


def test_wrong_issuer_is_rejected(new_account):
    account = new_account()
    _assert_rejected(_encode(_claims(account["id"], iss="someone-else")))


def test_access_token_of_deactivated_user_is_rejected(new_account):
    account = new_account()
    token = _tokens(account)["access_token"]
    assert client.get("/auth/me", headers=_bearer(token)).status_code == 200

    _set_active(account["email"], False)

    _assert_rejected(token)


# --------------------------------------------------------------------------
# Refresh tokens
# --------------------------------------------------------------------------


def test_refresh_rotates_tokens_and_revokes_previous(new_account):
    account = new_account()
    first = _tokens(account)

    response = _refresh(first["refresh_token"])
    assert response.status_code == 200
    second = response.json()

    assert second["refresh_token"] != first["refresh_token"]
    assert (
        client.get("/auth/me", headers=_bearer(second["access_token"])).status_code
        == 200
    )

    db = SessionLocal()
    try:
        rows = db.query(RefreshToken).filter(RefreshToken.user_id == account["id"]).all()
    finally:
        db.close()
    assert len(rows) == 2
    assert len({row.family_id for row in rows}) == 1
    assert sum(1 for row in rows if row.revoked_at is not None) == 1


def test_reusing_revoked_refresh_token_revokes_whole_family(new_account):
    account = new_account()
    first = _tokens(account)
    second = _refresh(first["refresh_token"]).json()

    reuse = _refresh(first["refresh_token"])
    assert reuse.status_code == 401

    assert _refresh(second["refresh_token"]).status_code == 401
    db = SessionLocal()
    try:
        rows = db.query(RefreshToken).filter(RefreshToken.user_id == account["id"]).all()
    finally:
        db.close()
    assert rows and all(row.revoked_at is not None for row in rows)


def test_unknown_refresh_token_is_rejected():
    assert _refresh("x" * 40).status_code == 401


def test_expired_refresh_token_is_rejected(new_account):
    account = new_account()
    raw = _tokens(account)["refresh_token"]
    db = SessionLocal()
    try:
        db.query(RefreshToken).filter(
            RefreshToken.token_hash == hash_refresh_token(raw)
        ).update({"expires_at": datetime.now(timezone.utc) - timedelta(hours=1)})
        db.commit()
    finally:
        db.close()

    assert _refresh(raw).status_code == 401


def test_refresh_is_rejected_for_inactive_user(new_account):
    account = new_account()
    raw = _tokens(account)["refresh_token"]
    _set_active(account["email"], False)

    assert _refresh(raw).status_code == 401


# --------------------------------------------------------------------------
# Logout
# --------------------------------------------------------------------------


def test_logout_revokes_session(new_account):
    account = new_account()
    raw = _tokens(account)["refresh_token"]

    response = client.post("/auth/logout", json={"refresh_token": raw})

    assert response.status_code == 204
    assert response.content == b""
    assert _refresh(raw).status_code == 401


def test_logout_with_unknown_token_returns_204():
    response = client.post("/auth/logout", json={"refresh_token": "x" * 40})

    assert response.status_code == 204


def test_logout_after_rotation_revokes_current_token(new_account):
    account = new_account()
    first = _tokens(account)
    second = _refresh(first["refresh_token"]).json()

    assert (
        client.post(
            "/auth/logout", json={"refresh_token": second["refresh_token"]}
        ).status_code
        == 204
    )
    assert _refresh(second["refresh_token"]).status_code == 401


# --------------------------------------------------------------------------
# Public health, OpenAPI, end-to-end isolation
# --------------------------------------------------------------------------


def test_health_is_public():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "service": "Axiom Cortex"}


def test_openapi_documents_auth_routes_and_drops_x_user_id():
    schema = app.openapi()

    for path, method in (
        ("/auth/register", "post"),
        ("/auth/login", "post"),
        ("/auth/refresh", "post"),
        ("/auth/logout", "post"),
        ("/auth/me", "get"),
    ):
        assert method in schema["paths"][path], f"{method} {path} missing"
    assert "X-User-Id" not in json.dumps(schema)


def test_cross_user_isolation_with_real_login(new_account):
    owner = new_account("owner")
    stranger = new_account("stranger")
    now = datetime.now(timezone.utc)

    db = SessionLocal()
    try:
        memory = create_memory(
            db,
            user_id=owner["id"],
            type="SKILL",
            content="isolation test memory",
            confidence=0.5,
            first_observed_at=now,
            last_observed_at=now,
        )
        db.commit()
        memory_id = memory.id
    finally:
        db.close()

    owner_headers = _bearer(_tokens(owner)["access_token"])
    stranger_headers = _bearer(_tokens(stranger)["access_token"])

    for suffix in ("", "/sources", "/history"):
        url = f"/memories/{memory_id}{suffix}"
        assert client.get(url, headers=owner_headers).status_code == 200
        assert client.get(url, headers=stranger_headers).status_code == 404

    owner_list = client.get("/memories", headers=owner_headers).json()["items"]
    stranger_list = client.get("/memories", headers=stranger_headers).json()["items"]
    assert any(item["id"] == str(memory_id) for item in owner_list)
    assert stranger_list == []


# --------------------------------------------------------------------------
# Auth configuration
# --------------------------------------------------------------------------


def test_auth_settings_reject_short_secret_and_bad_ttl():
    assert AuthSettings(_env_file=None, secret_key="x" * 32).secret_key == "x" * 32

    with pytest.raises(ValidationError):
        AuthSettings(_env_file=None, secret_key="x" * 31)
    with pytest.raises(ValidationError):
        AuthSettings(_env_file=None, secret_key="x" * 32, access_token_ttl_minutes=0)
    with pytest.raises(ValidationError):
        AuthSettings(_env_file=None, secret_key="x" * 32, access_token_ttl_minutes=61)
    with pytest.raises(ValidationError):
        AuthSettings(_env_file=None, secret_key="x" * 32, refresh_token_ttl_days=0)


def test_missing_secret_fails_configuration(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AUTH_SECRET_KEY", raising=False)
    get_auth_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="AUTH_SECRET_KEY"):
            get_auth_settings()
    finally:
        get_auth_settings.cache_clear()


def test_short_secret_error_does_not_leak_value(monkeypatch, tmp_path):
    short_value = "tooshort-SECRET-value"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AUTH_SECRET_KEY", short_value)
    get_auth_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError) as excinfo:
            get_auth_settings()
        assert short_value not in str(excinfo.value)
    finally:
        get_auth_settings.cache_clear()