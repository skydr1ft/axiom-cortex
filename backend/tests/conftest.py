"""
Test session setup (PHASE 2 - TASK 19).

Runs BEFORE any test module (and therefore before app.core.config /
app.core.database are imported):
1. Resolves and validates TEST_DATABASE_URL (no fallback to DATABASE_URL,
   must differ from the development database, name must contain "test").
2. Points DATABASE_URL at the validated test database, so the existing
   SessionLocal/engine used by every test connects to the TEST database.
3. Sets a random per-run AUTH_SECRET_KEY, so tests never use a real key.

If anything is unsafe the whole run aborts before any connection is
opened.

Then a session fixture verifies the connected database is a test
database at the current Alembic head, empties all application tables
once at the start (test database only) and fails if tests leak rows.
"""

import os
import secrets
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.db_safety import UnsafeTestDatabaseError, load_guarded_test_url  # noqa: E402

try:
    _TEST_DATABASE_URL = load_guarded_test_url(BACKEND_DIR)
except UnsafeTestDatabaseError as exc:
    pytest.exit(f"UNSAFE OR MISSING TEST DATABASE CONFIGURATION: {exc}", returncode=2)

os.environ["DATABASE_URL"] = _TEST_DATABASE_URL
os.environ["AUTH_SECRET_KEY"] = secrets.token_urlsafe(48)


@pytest.fixture(scope="session", autouse=True)
def _test_database_session_guard():
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import func, select, text

    import app.models  # noqa: F401  (registers every table on Base.metadata)
    from app.core.database import Base, engine

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    expected_head = ScriptDirectory.from_config(cfg).get_current_head()

    try:
        with engine.connect() as conn:
            db_name = conn.execute(text("SELECT current_database()")).scalar()
            current = MigrationContext.configure(conn).get_current_revision()
    except Exception as exc:
        pytest.exit(
            f"Cannot connect to the TEST database ({type(exc).__name__}). "
            "Create it and run: python scripts/migrate_test_db.py",
            returncode=2,
        )

    if "test" not in (db_name or "").lower():
        pytest.exit(
            f"Connected database '{db_name}' does not look like a test database. Aborting.",
            returncode=2,
        )
    if current != expected_head:
        pytest.exit(
            f"Test database is at revision {current}, expected {expected_head}. "
            "Run: python scripts/migrate_test_db.py",
            returncode=2,
        )

    tables = list(Base.metadata.sorted_tables)
    quoted = ", ".join(engine.dialect.identifier_preparer.quote(t.name) for t in tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE"))

    yield

    leaked = {}
    with engine.connect() as conn:
        for table in tables:
            count = conn.execute(select(func.count()).select_from(table)).scalar()
            if count:
                leaked[table.name] = count
    if leaked:
        pytest.fail(f"Tests leaked rows into the test database: {leaked}")