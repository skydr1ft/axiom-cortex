"""
Test database safety guard (PHASE 2 - TASK 19).

Tests must NEVER run against the development database. This module
validates a candidate TEST_DATABASE_URL and refuses anything unsafe.

Rules:
- TEST_DATABASE_URL must be set explicitly. There is NO fallback to
  DATABASE_URL.
- It must be a PostgreSQL URL that names a database.
- Its (host, port, database) target must differ from every known
  development DATABASE_URL (localhost / 127.0.0.1 / ::1 are treated as
  the same host, a missing port means 5432).
- The database name must contain "test".

Error messages never contain URLs or passwords - only host, port and
database name.

Limitation: the comparison is textual. Two different host names that
point at the same server cannot be detected; the dedicated test role
and the "test" naming rule are the second layer of defense.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path

from sqlalchemy.engine import URL, make_url


class UnsafeTestDatabaseError(RuntimeError):
    """Raised when the test database configuration is missing or unsafe."""


_LOCAL_HOSTS = frozenset({"", "localhost", "127.0.0.1", "::1", "0.0.0.0"})
_DEFAULT_PG_PORT = 5432


def database_target(url: URL) -> tuple[str, int, str]:
    """Normalized (host, port, database) used to compare two URLs."""
    host = (url.host or "").lower()
    if host in _LOCAL_HOSTS:
        host = "localhost"
    return host, url.port or _DEFAULT_PG_PORT, (url.database or "").lower()


def resolve_test_database_url(
    test_url: str | None, dev_urls: Iterable[str] = ()
) -> str:
    """Return test_url if it is safe, otherwise raise UnsafeTestDatabaseError."""
    if test_url is None or not test_url.strip():
        raise UnsafeTestDatabaseError(
            "TEST_DATABASE_URL is not set. Tests never fall back to "
            "DATABASE_URL. Set TEST_DATABASE_URL in the environment or in "
            "backend/.env.test."
        )

    try:
        parsed = make_url(test_url.strip())
    except Exception:
        raise UnsafeTestDatabaseError(
            "TEST_DATABASE_URL is not a valid SQLAlchemy URL."
        ) from None

    if not parsed.drivername.startswith("postgresql"):
        raise UnsafeTestDatabaseError(
            "TEST_DATABASE_URL must be a PostgreSQL URL (postgresql+psycopg://...)."
        )
    if not parsed.database:
        raise UnsafeTestDatabaseError("TEST_DATABASE_URL must name a database.")

    test_target = database_target(parsed)
    for dev_url in dev_urls:
        try:
            dev_target = database_target(make_url(dev_url))
        except Exception:
            continue
        if dev_target == test_target:
            host, port, name = test_target
            raise UnsafeTestDatabaseError(
                f"TEST_DATABASE_URL target ({host}:{port}/{name}) is identical "
                "to the development database. Refusing to run tests."
            )

    if "test" not in parsed.database.lower():
        raise UnsafeTestDatabaseError(
            f"Test database name '{parsed.database}' must contain 'test'."
        )

    return test_url.strip()


def _read_dotenv(path: Path) -> dict[str, str | None]:
    from dotenv import dotenv_values

    return dict(dotenv_values(path)) if path.exists() else {}


def load_guarded_test_url(
    backend_dir: Path, environ: Mapping[str, str] | None = None
) -> str:
    """
    Resolve TEST_DATABASE_URL (environment first, then backend/.env.test)
    and validate it against every development DATABASE_URL candidate
    (environment and backend/.env). Never falls back to DATABASE_URL.
    """
    env = os.environ if environ is None else environ
    dev_candidates = [
        value
        for value in (
            env.get("DATABASE_URL"),
            _read_dotenv(backend_dir / ".env").get("DATABASE_URL"),
        )
        if value
    ]
    test_url = env.get("TEST_DATABASE_URL") or _read_dotenv(
        backend_dir / ".env.test"
    ).get("TEST_DATABASE_URL")
    return resolve_test_database_url(test_url, dev_candidates)