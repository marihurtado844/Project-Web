"""add price estimates to travel options

Revision ID: 7d2c91e4a5b8
Revises: 09ed8b045e63
Create Date: 2026-12-29 21:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '7d2c91e4a5b8'
down_revision: Union[str, Sequence[str], None] = '09ed8b045e63'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FARE_BASIS_OLD = "fare_basis IN ('group_total', 'per_person', 'unknown')"
FARE_BASIS_NEW = "fare_basis IN ('group_total', 'per_person', 'unknown', 'estimated')"
ESTIMATE = (
    "(fare_basis = 'estimated' AND price_total_eur IS NULL AND price_low_eur IS NOT NULL"
    " AND price_high_eur IS NOT NULL AND price_low_eur >= 0"
    " AND price_high_eur >= price_low_eur)"
    " OR (fare_basis <> 'estimated' AND price_low_eur IS NULL AND price_high_eur IS NULL)"
)


def upgrade() -> None:
    with op.batch_alter_table('travel_options', schema=None) as batch_op:
        batch_op.add_column(sa.Column('price_low_eur', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.add_column(sa.Column('price_high_eur', sa.Numeric(precision=10, scale=2), nullable=True))
        batch_op.drop_constraint('ck_travel_options_fare_basis', type_='check')
        batch_op.create_check_constraint('ck_travel_options_fare_basis', FARE_BASIS_NEW)
        batch_op.create_check_constraint('ck_travel_options_estimate', ESTIMATE)


def downgrade() -> None:
    # An estimate is not a stored quote: it is worked out again with each search.
    op.execute("DELETE FROM travel_options WHERE fare_basis = 'estimated'")
    with op.batch_alter_table('travel_options', schema=None) as batch_op:
        batch_op.drop_constraint('ck_travel_options_estimate', type_='check')
        batch_op.drop_constraint('ck_travel_options_fare_basis', type_='check')
        batch_op.create_check_constraint('ck_travel_options_fare_basis', FARE_BASIS_OLD)
        batch_op.drop_column('price_high_eur')
        batch_op.drop_column('price_low_eur')
