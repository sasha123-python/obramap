"""Add available_until column to contractor_profiles (auto-expires after 7 days).

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-30 22:35:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0018'
down_revision = '0017'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('contractor_profiles', sa.Column('available_until', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('contractor_profiles', 'available_until')
