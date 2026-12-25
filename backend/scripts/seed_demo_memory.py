"""
OPTIONAL local check helper (TASK 21): adds ONE confirmed demo memory to an
existing account in the DEVELOPMENT database, so search_memory has something
to find. Not part of the product; there is still no memory-writing API/tool.

    python scripts/seed_demo_memory.py
"""

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))
os.chdir(BACKEND_DIR)

from app.core.database import SessionLocal  # noqa: E402
from app.models import User  # noqa: E402
from app.services.memory_service import create_memory  # noqa: E402
from app.services.memory_source_service import create_memory_source  # noqa: E402


def main() -> int:
    email = input("Account email: ").strip().lower()
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == email).one_or_none()
        if user is None:
            print("No such account. Register it first (see README).")
            return 1
        memory = create_memory(
            db, user_id=user.id, type="SKILL",
            content="Demo memory: the user's favorite test fruit is pomegranate.",
            confidence=0.9, first_observed_at=now, last_observed_at=now,
            status="CONFIRMED",
        )
        create_memory_source(db, user.id, memory.id, "manual_input", 1.0, now)
        db.commit()
    print("Demo memory added.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())