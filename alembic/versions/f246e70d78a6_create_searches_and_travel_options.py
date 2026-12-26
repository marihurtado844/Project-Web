"""create searches and travel options tables

Revision ID: f246e70d78a6
Revises: 37448afc5c3b
Create Date: 2026-12-26 20:17:56.963307

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f246e70d78a6'
down_revision: Union[str, Sequence[str], None] = '37448afc5c3b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('searches',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('origin_city', sa.String(length=100), nullable=False),
    sa.Column('destination_city', sa.String(length=100), nullable=False),
    sa.Column('trip_type', sa.String(length=16), nullable=False),
    sa.Column('departure_date', sa.Date(), nullable=False),
    sa.Column('return_date', sa.Date(), nullable=True),
    sa.Column('adults', sa.Integer(), nullable=False),
    sa.Column('children', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('infants', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('is_saved', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    sa.CheckConstraint("(trip_type = 'one_way' AND return_date IS NULL) OR (trip_type = 'round_trip' AND return_date IS NOT NULL AND return_date >= departure_date)", name='ck_searches_return_date'),
    sa.CheckConstraint("trip_type IN ('one_way', 'round_trip')", name='ck_searches_trip_type'),
    sa.CheckConstraint('adults >= 1', name='ck_searches_adults_min'),
    sa.CheckConstraint('children >= 0', name='ck_searches_children_min'),
    sa.CheckConstraint('infants >= 0 AND infants <= adults', name='ck_searches_infants_range'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_searches_user_id_users', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name='pk_searches')
    )
    with op.batch_alter_table('searches', schema=None) as batch_op:
        batch_op.create_index('ix_searches_user_id_created_at', ['user_id', 'created_at'], unique=False)

    op.create_table('travel_options',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('search_id', sa.Integer(), nullable=False),
    sa.Column('direction', sa.String(length=16), nullable=False),
    sa.Column('mode', sa.String(length=16), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('carrier', sa.String(length=100), nullable=True),
    sa.Column('origin_place', sa.String(length=100), nullable=False),
    sa.Column('destination_place', sa.String(length=100), nullable=False),
    sa.Column('depart_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('arrive_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('duration_min', sa.Integer(), nullable=False),
    sa.Column('stops', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('price_total_eur', sa.Numeric(precision=10, scale=2), nullable=True),
    sa.Column('fare_basis', sa.String(length=16), server_default='unknown', nullable=False),
    sa.Column('co2_kg', sa.Float(), nullable=True),
    sa.Column('booking_url', sa.String(length=2048), nullable=True),
    sa.Column('quoted_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('is_demo', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.CheckConstraint("direction IN ('outbound', 'return')", name='ck_travel_options_direction'),
    sa.CheckConstraint("fare_basis IN ('group_total', 'per_person', 'unknown')", name='ck_travel_options_fare_basis'),
    sa.CheckConstraint("mode IN ('flight', 'coach', 'train')", name='ck_travel_options_mode'),
    sa.CheckConstraint('duration_min > 0', name='ck_travel_options_duration'),
    sa.CheckConstraint('price_total_eur IS NULL OR price_total_eur >= 0', name='ck_travel_options_price'),
    sa.CheckConstraint('stops >= 0', name='ck_travel_options_stops'),
    sa.ForeignKeyConstraint(['search_id'], ['searches.id'], name='fk_travel_options_search_id_searches', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name='pk_travel_options')
    )
    with op.batch_alter_table('travel_options', schema=None) as batch_op:
        batch_op.create_index('ix_travel_options_search_id', ['search_id'], unique=False)



def downgrade() -> None:
    with op.batch_alter_table('travel_options', schema=None) as batch_op:
        batch_op.drop_index('ix_travel_options_search_id')

    op.drop_table('travel_options')
    with op.batch_alter_table('searches', schema=None) as batch_op:
        batch_op.drop_index('ix_searches_user_id_created_at')

    op.drop_table('searches')
