"""create provider usage table

Revision ID: 09ed8b045e63
Revises: 3ab03e0f7bfb
Create Date: 2026-12-29 18:41:33.110936

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '09ed8b045e63'
down_revision: Union[str, Sequence[str], None] = '3ab03e0f7bfb'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('provider_usage',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('month', sa.String(length=7), nullable=False),
    sa.Column('calls', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.CheckConstraint('calls >= 0', name='ck_provider_usage_calls'),
    sa.PrimaryKeyConstraint('id', name='pk_provider_usage'),
    sa.UniqueConstraint('provider', 'month', name='uq_provider_usage_provider_month')
    )


def downgrade() -> None:
    op.drop_table('provider_usage')
