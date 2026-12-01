import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.models import Conversation, Message, User


def _make_user(db, email: str | None = None) -> User:
    unique_suffix = uuid.uuid4().hex[:8]
    user = User(
        email=email or f"constraint_test_{unique_suffix}@axiomcortex.test",
        display_name="Constraint Test User",
    )
    db.add(user)
    db.flush()
    return user


def _make_conversation(db, user: User, provider_conversation_id: str | None = None) -> Conversation:
    conversation = Conversation(
        user_id=user.id,
        provider="claude",
        source_type="live_api",
        title="Constraint test conversation",
        provider_conversation_id=provider_conversation_id,
        started_at=datetime.now(timezone.utc),
    )
    db.add(conversation)
    db.flush()
    return conversation


def test_duplicate_email_is_rejected():
    """Ayni email iki kez User olarak kaydedilemez (case-insensitive)."""
    db = SessionLocal()
    user_a = None
    user_b = None
    try:
        unique_suffix = uuid.uuid4().hex[:8]
        email = f"Duplicate_Test_{unique_suffix}@Axiomcortex.test"

        user_a = _make_user(db, email=email)
        db.commit()

        # Ayni email, farkli harf buyuklugu ile tekrar denenirse
        # normalize edildigi icin unique constraint bunu yakalamali.
        user_b = User(email=email.lower(), display_name="Duplicate attempt")
        db.add(user_b)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    finally:
        if user_a is not None:
            db.query(User).filter(User.id == user_a.id).delete()
        db.commit()
        db.close()


def test_email_is_normalized_to_lowercase():
    """Buyuk/kucuk harf farkli girilen email, database'e kucuk harfle yazilir."""
    db = SessionLocal()
    user = None
    try:
        unique_suffix = uuid.uuid4().hex[:8]
        raw_email = f"MixedCase_{unique_suffix}@AxiomCortex.test"

        user = User(email=raw_email, display_name="Mixed Case User")
        db.add(user)
        db.commit()
        db.refresh(user)

        assert user.email == raw_email.strip().lower()

    finally:
        if user is not None:
            db.query(User).filter(User.id == user.id).delete()
        db.commit()
        db.close()


def test_duplicate_sequence_index_in_same_conversation_is_rejected():
    """Ayni conversation icinde ayni sequence_index iki mesajda kullanilamaz."""
    db = SessionLocal()
    user = None
    conversation = None
    message_a = None
    try:
        user = _make_user(db)
        conversation = _make_conversation(db, user)

        message_a = Message(
            conversation_id=conversation.id,
            role="user",
            content="first message",
            sequence_index=1,
            sent_at=datetime.now(timezone.utc),
        )
        db.add(message_a)
        db.commit()

        message_b = Message(
            conversation_id=conversation.id,
            role="assistant",
            content="second message with duplicate sequence_index",
            sequence_index=1,
            sent_at=datetime.now(timezone.utc),
        )
        db.add(message_b)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    finally:
        if conversation is not None:
            db.query(Message).filter(
                Message.conversation_id == conversation.id
            ).delete()
            db.query(Conversation).filter(
                Conversation.id == conversation.id
            ).delete()
        if user is not None:
            db.query(User).filter(User.id == user.id).delete()
        db.commit()
        db.close()


def test_same_sequence_index_allowed_across_different_conversations():
    """Farkli conversation'larda ayni sequence_index kullanilabilir."""
    db = SessionLocal()
    user = None
    conversation_a = None
    conversation_b = None
    try:
        user = _make_user(db)
        conversation_a = _make_conversation(db, user)
        conversation_b = _make_conversation(db, user)

        message_a = Message(
            conversation_id=conversation_a.id,
            role="user",
            content="message in conversation A",
            sequence_index=1,
            sent_at=datetime.now(timezone.utc),
        )
        message_b = Message(
            conversation_id=conversation_b.id,
            role="user",
            content="message in conversation B",
            sequence_index=1,
            sent_at=datetime.now(timezone.utc),
        )
        db.add_all([message_a, message_b])
        db.commit()

        assert message_a.sequence_index == message_b.sequence_index == 1
        assert message_a.conversation_id != message_b.conversation_id

    finally:
        for conv in (conversation_a, conversation_b):
            if conv is not None:
                db.query(Message).filter(
                    Message.conversation_id == conv.id
                ).delete()
                db.query(Conversation).filter(Conversation.id == conv.id).delete()
        if user is not None:
            db.query(User).filter(User.id == user.id).delete()
        db.commit()
        db.close()


def test_conversation_requires_existing_user():
    """Var olmayan bir user_id ile Conversation olusturulamaz (FK ihlali)."""
    db = SessionLocal()
    try:
        fake_user_id = uuid.uuid4()
        conversation = Conversation(
            user_id=fake_user_id,
            provider="claude",
            source_type="live_api",
            started_at=datetime.now(timezone.utc),
        )
        db.add(conversation)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    finally:
        db.close()


def test_user_conversation_message_relationship_end_to_end():
    """User -> Conversation -> Message iliskisinin butunluk icinde calistigini dogrular."""
    db = SessionLocal()
    user = None
    conversation = None
    try:
        user = _make_user(db)
        conversation = _make_conversation(db, user)

        message = Message(
            conversation_id=conversation.id,
            role="user",
            content="end to end relationship test",
            sequence_index=1,
            sent_at=datetime.now(timezone.utc),
        )
        db.add(message)
        db.commit()

        db.refresh(user)
        db.refresh(conversation)

        assert conversation.user_id == user.id
        assert conversation.messages[0].content == "end to end relationship test"
        assert user.conversations[0].id == conversation.id

    finally:
        if conversation is not None:
            db.query(Message).filter(
                Message.conversation_id == conversation.id
            ).delete()
            db.query(Conversation).filter(
                Conversation.id == conversation.id
            ).delete()
        if user is not None:
            db.query(User).filter(User.id == user.id).delete()
        db.commit()
        db.close()