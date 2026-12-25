import httpx
import pytest

from mcp_server import cli, config, credentials
from mcp_server.credentials import CredentialStore
from mcp_server.errors import (
    BackendError,
    ConfigError,
    CredentialStoreError,
    LoginFailedError,
    NotLoggedInError,
)
from tests.mcp_fakes import FakeApi, MemoryBackend, make, memory


def logged_in(api, **kwargs):
    client, backend = make(api, **kwargs)
    client.login("a@b.co", "right-password")
    return client, backend


def stored(backend):
    return list(backend.data.values())


def test_login_stores_only_the_refresh_token():
    api = FakeApi()
    _, backend = logged_in(api)
    assert stored(backend) == [api.refresh_token]
    assert "right-password" not in str(backend.data)
    assert api.access_token not in str(backend.data)


def test_failed_login_stores_nothing():
    client, backend = make(FakeApi())
    with pytest.raises(LoginFailedError) as excinfo:
        client.login("a@b.co", "wrong-password")
    assert "wrong-password" not in str(excinfo.value)
    assert backend.data == {}


def test_requests_carry_the_bearer_token():
    api = FakeApi([memory(1, "Python")])
    client, _ = logged_in(api)
    client.get("/memories", params={"q": "python"})
    assert api.requests[-1].headers["authorization"] == f"Bearer {api.access_token}"


def test_new_process_refreshes_and_stores_the_rotated_token():
    api = FakeApi()
    _, backend = logged_in(api)
    first = api.refresh_token
    fresh, _ = make(api, backend=backend)
    fresh.get("/memories", params={"q": "x"})
    assert stored(backend) == [api.refresh_token]
    assert api.refresh_token != first


def test_rejected_access_token_is_refreshed_once_and_retried():
    api = FakeApi([memory(1, "Python")])
    client, backend = logged_in(api)
    api.access_token = "invalidated-on-server"
    assert client.get("/memories", params={"q": "python"})["items"]
    assert [r.url.path for r in api.requests].count("/auth/refresh") == 1
    assert stored(backend) == [api.refresh_token]


def test_expired_access_token_is_refreshed_before_use():
    api = FakeApi()
    client, _ = logged_in(api)
    client._expires_at = 0
    client.get("/memories", params={"q": "x"})
    assert [r.url.path for r in api.requests][-2:] == ["/auth/refresh", "/memories"]


def test_two_clients_sharing_the_store_never_reuse_a_token(tmp_path):
    api = FakeApi()
    first, backend = logged_in(api, lock_file=tmp_path / "lock")
    second, _ = make(api, backend=backend, lock_file=tmp_path / "lock")
    for client in (first, second, first, second):
        client.get("/memories", params={"q": "x"})
    assert api.revoked_family is False


def test_revoked_session_is_removed_and_reported():
    api = FakeApi()
    _, backend = logged_in(api)
    api.revoked_family = True
    fresh, _ = make(api, backend=backend)
    with pytest.raises(NotLoggedInError) as excinfo:
        fresh.get("/memories", params={"q": "x"})
    assert backend.data == {}
    assert "refresh-secret" not in str(excinfo.value)


def test_logout_revokes_and_deletes_and_blocks_a_running_server():
    api = FakeApi()
    server, backend = logged_in(api)
    other, _ = make(api, backend=backend)
    assert other.logout() is True
    assert api.revoked_family and backend.data == {}
    with pytest.raises(NotLoggedInError):
        server.get("/memories", params={"q": "x"})


def test_logout_keeps_session_when_backend_is_unreachable():
    api = FakeApi()
    _, backend = logged_in(api)

    def down(request):
        raise httpx.ConnectError("boom", request=request)

    offline, _ = make(down, backend=backend)
    with pytest.raises(BackendError):
        offline.logout()
    assert backend.data
    assert offline.logout(local_only=True) is True
    assert backend.data == {}


def test_failed_credential_write_revokes_the_new_session():
    class ReadOnly(MemoryBackend):
        def set_password(self, *args):
            raise OSError("vault says no: secret")

    api = FakeApi()
    client, backend = make(api, backend=ReadOnly())
    with pytest.raises(CredentialStoreError) as excinfo:
        client.login("a@b.co", "right-password")
    assert api.revoked_family and backend.data == {}
    assert "secret" not in str(excinfo.value).replace("securely", "")


def test_unavailable_os_store_fails_without_fallback(monkeypatch):
    import keyring.backends.SecretService as secret_service

    monkeypatch.setattr(credentials.sys, "platform", "linux")

    class Unusable:
        @property
        def priority(self):
            raise RuntimeError("no daemon")

    monkeypatch.setattr(secret_service, "Keyring", Unusable)
    with pytest.raises(CredentialStoreError, match="Nothing was written"):
        CredentialStore("x").check()


def test_keyring_environment_override_is_ignored(monkeypatch):
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyrings.alt.file.PlaintextKeyring")
    try:
        backend = credentials._os_backend()
    except CredentialStoreError:
        return
    assert "alt" not in type(backend).__module__


def test_base_url_rules(monkeypatch):
    monkeypatch.delenv("AXIOM_BASE_URL", raising=False)
    assert config.base_url() == "http://127.0.0.1:8000"
    for bad in ("http://example.com", "ftp://localhost", "http://u:p@localhost"):
        monkeypatch.setenv("AXIOM_BASE_URL", bad)
        with pytest.raises(ConfigError):
            config.base_url()
    monkeypatch.setenv("AXIOM_BASE_URL", "https://example.com/")
    assert config.base_url() == "https://example.com"


def test_cli_does_not_accept_a_password_argument():
    with pytest.raises(SystemExit):
        cli.main(["login", "--password", "x"])


def test_package_never_touches_the_database_or_backend_code():
    from pathlib import Path

    for path in Path(credentials.__file__).parent.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        for forbidden in ("import sqlalchemy", "from sqlalchemy", "from app", "import app", "psycopg"):
            assert forbidden not in source, f"{path.name}: {forbidden}"