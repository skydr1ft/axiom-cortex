from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, String, event, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.database import Base


class MemorySource(Base):
    __tablename__ = "memory_sources"
    __table_args__ = (
        CheckConstraint(
            "extraction_confidence >= 0.0 AND extraction_confidence <= 1.0",
            name="ck_memory_sources_extraction_confidence_range",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    memory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_type: Mapped[str] = mapped_column(String(50), nullable=False)
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=True,
    )
    # Who/how the memory was captured, as declared by the client (TASK 22).
    provider: Mapped[str | None] = mapped_column(String(50), nullable=True)
    capture_method: Mapped[str | None] = mapped_column(String(50), nullable=True)
    extraction_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    memory: Mapped["Memory"] = relationship("Memory", back_populates="sources")
    message: Mapped["Message | None"] = relationship("Message")
    conversation: Mapped["Conversation | None"] = relationship("Conversation")

    def __repr__(self) -> str:
        return f"<MemorySource id={self.id} source_type={self.source_type}>"


@event.listens_for(MemorySource, "before_insert")
@event.listens_for(MemorySource, "before_update")
def _validate_source_type_message_id_invariant(mapper, connection, target: "MemorySource") -> None:
    """
    Application-level invariant (PHASE 1 - TASK 5, bolum 5):
    source_type == "message" ise message_id NULL olamaz.
    source_type != "message" ise message_id serbesttir.

    Bu bilincli olarak DB seviyesinde bir CHECK constraint DEGIL,
    application-level (ORM event) olarak tutuluyor.
    """
    if target.source_type == "message" and target.message_id is None:
        raise ValueError(
            "MemorySource.source_type == 'message' ise message_id NULL olamaz."
        )