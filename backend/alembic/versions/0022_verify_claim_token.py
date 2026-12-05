"""Cross-device auto-login after email confirmation: claim_hash + claimed_at on email_tokens.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-05 16:20:00
"""
import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("email_tokens", sa.Column("claim_hash", sa.String(length=64), nullable=True))
    op.add_column("email_tokens", sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint("uq_email_tokens_claim_hash", "email_tokens", ["claim_hash"])


def downgrade() -> None:
    op.drop_constraint("uq_email_tokens_claim_hash", "email_tokens", type_="unique")
    op.drop_column("email_tokens", "claimed_at")
    op.drop_column("email_tokens", "claim_hash")
