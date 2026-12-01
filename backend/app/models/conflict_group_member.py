from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class ConflictGroupMember(Base):
    __tablename__ = "conflict_group_members"
    __table_args__ = (
        UniqueConstraint(
            "conflict_group_id", "memory_id", name="uq_conflict_group_member"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    conflict_group_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conflict_groups.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    memory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    conflict_group: Mapped["ConflictGroup"] = relationship(
        "ConflictGroup", back_populates="members"
    )
    memory: Mapped["Memory"] = relationship(
        "Memory", back_populates="conflict_group_members"
    )

    def __repr__(self) -> str:
        return f"<ConflictGroupMember id={self.id}>"