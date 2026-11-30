"""Create daily_stats table for pre-aggregated admin statistics.

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-30 23:10:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0020'
down_revision = '0019'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'daily_stats',
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('new_clients', sa.Integer(), server_default='0', nullable=False),
        sa.Column('new_contractors', sa.Integer(), server_default='0', nullable=False),
        sa.Column('new_jobs', sa.Integer(), server_default='0', nullable=False),
        sa.Column('new_chats', sa.Integer(), server_default='0', nullable=False),
        sa.Column('new_reports', sa.Integer(), server_default='0', nullable=False),
        sa.Column('new_bans', sa.Integer(), server_default='0', nullable=False),
        sa.Column('categories_json', sa.JSON(), nullable=False),
        sa.Column('districts_json', sa.JSON(), nullable=False),
        sa.Column('computed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('day', name='pk_daily_stats'),
    )


def downgrade() -> None:
    op.drop_table('daily_stats')
