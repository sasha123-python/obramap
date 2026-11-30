"""Add preferred language column to users (es/en/ru/ca).

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-30 22:20:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('lang', sa.String(length=5), server_default='es', nullable=False))


def downgrade() -> None:
    op.drop_column('users', 'lang')
