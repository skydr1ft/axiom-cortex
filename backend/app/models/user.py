from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.sql import func

from app.core.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    email: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False, index=True
    )
    hashed_password: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    conversations: Mapped[list["Conversation"]] = relationship(
        "Conversation",
        back_populates="user",
    )

    memories: Mapped[list["Memory"]] = relationship(
        "Memory",
        back_populates="user",
    )

    conflict_groups: Mapped[list["ConflictGroup"]] = relationship(
        "ConflictGroup",
        back_populates="user",
    )

    @validates("email")
    def _normalize_email(self, key: str, value: str) -> str:
        """
        Email'i database'e yazilmadan once normalize eder (bosluk temizleme +
        kucuk harfe cevirme). Boylece "User@Example.com" ve "user@example.com"
        ayni kullanici olarak degerlendirilir ve unique constraint bunu yakalar.
        Authentication henuz implement edilmedi, bu sadece veri tutarliligi
        icindir.
        """
        if value is None:
            return value
        return value.strip().lower()

    def __repr__(self) -> str:
        return f"<User id={self.id} email={self.email}>"