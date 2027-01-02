"""add coordinates to travel options

Revision ID: b5e1c0d4a9f2
Revises: 7d2c91e4a5b8
Create Date: 2027-01-02 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b5e1c0d4a9f2'
down_revision: Union[str, Sequence[str], None] = '7d2c91e4a5b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = ('origin_latitude', 'origin_longitude', 'destination_latitude', 'destination_longitude')


def _end_check(end: str) -> str:
    lat, lon = f"{end}_latitude", f"{end}_longitude"
    return (
        f"({lat} IS NULL AND {lon} IS NULL) OR ({lat} IS NOT NULL AND {lon} IS NOT NULL"
        f" AND {lat} BETWEEN -90 AND 90 AND {lon} BETWEEN -180 AND 180)"
    )


# A copy, not an import of app.models: a migration must not change when the model does.
COORDINATES_CHECK = f"({_end_check('origin')}) AND ({_end_check('destination')})"


def upgrade() -> None:
    # Nullable: the options saved before this migration have no coordinates.
    with op.batch_alter_table('travel_options', schema=None) as batch_op:
        for name in COLUMNS:
            batch_op.add_column(sa.Column(name, sa.Float(), nullable=True))
        batch_op.create_check_constraint('ck_travel_options_coordinates', COORDINATES_CHECK)


def downgrade() -> None:
    with op.batch_alter_table('travel_options', schema=None) as batch_op:
        batch_op.drop_constraint('ck_travel_options_coordinates', type_='check')
        for name in reversed(COLUMNS):
            batch_op.drop_column(name)
