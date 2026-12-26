"""add memory capture fields

Revision ID: b52d8e3a1c67
Revises: a41f7c2d9b85
Create Date: 2026-12-25 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b52d8e3a1c67'
down_revision: Union[str, Sequence[str], None] = 'a41f7c2d9b85'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('memories', sa.Column('update_of_id', sa.UUID(), nullable=True))
    op.create_foreign_key('fk_memories_update_of_id', 'memories', 'memories',
                          ['update_of_id'], ['id'], ondelete='SET NULL')
    op.create_index(op.f('ix_memories_update_of_id'), 'memories', ['update_of_id'])
    op.add_column('memory_sources', sa.Column('provider', sa.String(length=50), nullable=True))
    op.add_column('memory_sources', sa.Column('capture_method', sa.String(length=50), nullable=True))


def downgrade() -> None:
    op.drop_column('memory_sources', 'capture_method')
    op.drop_column('memory_sources', 'provider')
    op.drop_index(op.f('ix_memories_update_of_id'), table_name='memories')
    op.drop_constraint('fk_memories_update_of_id', 'memories', type_='foreignkey')
    op.drop_column('memories', 'update_of_id')