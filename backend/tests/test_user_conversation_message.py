import uuid
from datetime import datetime, timezone

from app.core.database import SessionLocal
from app.models import Conversation, Message, User


def test_user_conversation_message_roundtrip():
    """
    User -> Conversation -> Message iliskisinin gercekten
    database'e yazilip geri okunabildigini dogrular.
    Test sonunda olusturdugu veriyi kendisi temizler.
    """
    db = SessionLocal()
    user = None
    conversation = None
    message = None

    try:
        unique_suffix = uuid.uuid4().hex[:8]

        user = User(
            email=f"integration_test_{unique_suffix}@axiomcortex.test",
            display_name="Integration Test User",
        )
        db.add(user)
        db.flush()

        conversation = Conversation(
            user_id=user.id,
            provider="claude",
            source_type="live_api",
            title="Integration test conversation",
            started_at=datetime.now(timezone.utc),
        )
        db.add(conversation)
        db.flush()

        message = Message(
            conversation_id=conversation.id,
            role="user",
            content="This is a test message.",
            sequence_index=1,
            sent_at=datetime.now(timezone.utc),
        )
        db.add(message)
        db.commit()

        db.refresh(user)
        db.refresh(conversation)
        db.refresh(message)

        assert message.conversation_id == conversation.id
        assert conversation.user_id == user.id
        assert conversation.messages[0].id == message.id
        assert user.conversations[0].id == conversation.id

    finally:
        # Test verisini database'den temizle
        if message is not None:
            db.query(Message).filter(Message.id == message.id).delete()
        if conversation is not None:
            db.query(Conversation).filter(Conversation.id == conversation.id).delete()
        if user is not None:
            db.query(User).filter(User.id == user.id).delete()
        db.commit()
        db.close()