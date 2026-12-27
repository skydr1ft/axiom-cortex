"""add memory time plan

Revision ID: c7a1f4e29d30
Revises: b52d8e3a1c67
Create Date: 2026-12-27 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c7a1f4e29d30'
down_revision: Union[str, Sequence[str], None] = 'b52d8e3a1c67'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('memories', sa.Column('review_after', sa.DateTime(timezone=True), nullable=True))
    op.add_column('memories', sa.Column('expected_content', sa.Text(), nullable=True))
    op.create_index(op.f('ix_memories_review_after'), 'memories', ['review_after'])


def downgrade() -> None:
    op.drop_index(op.f('ix_memories_review_after'), table_name='memories')
    op.drop_column('memories', 'expected_content')
    op.drop_column('memories', 'review_after')
