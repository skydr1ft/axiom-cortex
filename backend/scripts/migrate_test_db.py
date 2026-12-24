"""
Apply Alembic migrations to the TEST database only (PHASE 2 - TASK 19).

Usage (from backend/, with the virtualenv active):
    python scripts/migrate_test_db.py

Uses the same guard as the test suite: refuses to run unless
TEST_DATABASE_URL is set, differs from the development database and
names a database containing "test". Never prints URLs or passwords.
"""

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy.engine import make_url  # noqa: E402

from app.core.db_safety import UnsafeTestDatabaseError, load_guarded_test_url  # noqa: E402


def main() -> int:
    try:
        url = load_guarded_test_url(BACKEND_DIR)
    except UnsafeTestDatabaseError as exc:
        print(f"REFUSED: {exc}")
        return 2

    os.environ["DATABASE_URL"] = url

    from alembic import command
    from alembic.config import Config

    parsed = make_url(url)
    print(
        f"Target: database={parsed.database} "
        f"host={parsed.host or 'local'} port={parsed.port or 5432}"
    )

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    try:
        command.upgrade(cfg, "head")
    except Exception as exc:
        print(
            f"FAILED: {type(exc).__name__}. Check that the test database and role "
            "exist and that the password in .env.test is correct."
        )
        return 1

    print("Test database is at head.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())