"""harden conversations and messages constraints

Revision ID: 7f7160cf4235
Revises: 52fbd7ccfa2d
Create Date: 2026-08-23 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7f7160cf4235'
down_revision: Union[str, Sequence[str], None] = '52fbd7ccfa2d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # conversations: ayni kullanicinin ayni provider'dan ayni harici
    # conversation'i iki kez import etmesini engelle. provider_conversation_id
    # NULL olan kayitlar (manuel/orijinal konusmalar) bu constraint'ten
    # etkilenmez.
    op.create_index(
        "ux_conversations_user_provider_provider_conversation_id",
        "conversations",
        ["user_id", "provider", "provider_conversation_id"],
        unique=True,
        postgresql_where=sa.text("provider_conversation_id IS NOT NULL"),
    )

    # messages: ayni conversation icinde ayni harici mesajin iki kez
    # yazilmasini engelle. provider_message_id NULL olan kayitlar bu
    # constraint'ten etkilenmez.
    op.create_index(
        "ux_messages_conversation_provider_message_id",
        "messages",
        ["conversation_id", "provider_message_id"],
        unique=True,
        postgresql_where=sa.text("provider_message_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        "ux_messages_conversation_provider_message_id",
        table_name="messages",
    )
    op.drop_index(
        "ux_conversations_user_provider_provider_conversation_id",
        table_name="conversations",
    )