from pathlib import Path

import pytest
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

from app.core.db_safety import (
    UnsafeTestDatabaseError,
    database_target,
    load_guarded_test_url,
    resolve_test_database_url,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]

DEV_URL = "postgresql+psycopg://dev_user:DevPw123@localhost:5432/axiomcortex"
TEST_URL = "postgresql+psycopg://test_user:TestPw456@localhost:5432/axiomcortex_test"


def test_missing_test_url_is_rejected():
    with pytest.raises(UnsafeTestDatabaseError, match="TEST_DATABASE_URL is not set"):
        resolve_test_database_url(None, [DEV_URL])


def test_blank_test_url_is_rejected():
    with pytest.raises(UnsafeTestDatabaseError, match="TEST_DATABASE_URL is not set"):
        resolve_test_database_url("   ", [DEV_URL])


def test_unparseable_url_is_rejected_without_leaking_input():
    with pytest.raises(UnsafeTestDatabaseError) as exc:
        resolve_test_database_url("not a url TestPw456", [DEV_URL])
    assert "TestPw456" not in str(exc.value)


def test_non_postgres_driver_is_rejected():
    with pytest.raises(UnsafeTestDatabaseError, match="PostgreSQL"):
        resolve_test_database_url("sqlite:///x_test.db", [DEV_URL])


def test_missing_database_name_is_rejected():
    with pytest.raises(UnsafeTestDatabaseError, match="must name a database"):
        resolve_test_database_url("postgresql+psycopg://u:p@localhost:5432/", [DEV_URL])


def test_identical_target_as_development_is_rejected():
    dev_same_target = "postgresql+psycopg://other:OtherPw@localhost:5432/axiomcortex_test"
    with pytest.raises(UnsafeTestDatabaseError, match="identical") as exc:
        resolve_test_database_url(TEST_URL, [dev_same_target])
    assert "TestPw456" not in str(exc.value)
    assert "OtherPw" not in str(exc.value)


def test_loopback_aliases_and_default_port_count_as_same_target():
    dev = "postgresql+psycopg://a:b@localhost/shared_test"
    test = "postgresql+psycopg://c:d@127.0.0.1:5432/shared_test"
    with pytest.raises(UnsafeTestDatabaseError, match="identical"):
        resolve_test_database_url(test, [dev])


def test_database_name_without_test_is_rejected():
    url = "postgresql+psycopg://u:TestPw456@localhost:5432/otherdb"
    with pytest.raises(UnsafeTestDatabaseError, match="must contain 'test'") as exc:
        resolve_test_database_url(url, [DEV_URL])
    assert "TestPw456" not in str(exc.value)


def test_valid_separate_test_database_is_accepted():
    assert resolve_test_database_url(TEST_URL, [DEV_URL]) == TEST_URL


def test_loader_never_falls_back_to_development_url(tmp_path):
    (tmp_path / ".env").write_text(f"DATABASE_URL={DEV_URL}\n")
    with pytest.raises(UnsafeTestDatabaseError, match="TEST_DATABASE_URL is not set"):
        load_guarded_test_url(tmp_path, environ={})


def test_loader_reads_env_test_file(tmp_path):
    (tmp_path / ".env").write_text(f"DATABASE_URL={DEV_URL}\n")
    (tmp_path / ".env.test").write_text(f"TEST_DATABASE_URL={TEST_URL}\n")
    assert load_guarded_test_url(tmp_path, environ={}) == TEST_URL


def test_loader_environment_takes_precedence_over_env_test_file(tmp_path):
    from_env = "postgresql+psycopg://u:p@localhost:5432/env_test_db"
    from_file = "postgresql+psycopg://u:p@localhost:5432/file_test_db"
    (tmp_path / ".env.test").write_text(f"TEST_DATABASE_URL={from_file}\n")
    assert (
        load_guarded_test_url(tmp_path, environ={"TEST_DATABASE_URL": from_env})
        == from_env
    )


def test_loader_rejects_when_environment_database_url_matches_test():
    environ = {"DATABASE_URL": TEST_URL, "TEST_DATABASE_URL": TEST_URL}
    with pytest.raises(UnsafeTestDatabaseError, match="identical"):
        load_guarded_test_url(BACKEND_DIR, environ=environ)


def test_session_is_bound_to_a_test_database_not_the_development_one():
    from app.core.config import settings
    from app.core.database import engine

    parsed = make_url(settings.database_url)
    assert "test" in (parsed.database or "").lower()
    assert engine.url.database == parsed.database

    dev_url = dotenv_values(BACKEND_DIR / ".env").get("DATABASE_URL")
    if dev_url:
        assert database_target(parsed) != database_target(make_url(dev_url))