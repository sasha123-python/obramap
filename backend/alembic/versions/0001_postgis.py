"""enable postgis

Revision ID: 0001
Revises:
Create Date: 2026-11-28
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")


def downgrade() -> None:
    pass  # never drop postgis: other DB objects may depend on it
