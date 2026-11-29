"""payment disputes (in-app + bank chargebacks), transfer retries

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-29 12:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # a new enum value cannot be used in the transaction that adds it → own autocommit block
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE payment_status ADD VALUE IF NOT EXISTS 'disputed'")
    op.add_column('payments', sa.Column('transfer_attempt', sa.Integer(), server_default='0', nullable=False))
    op.add_column('payments', sa.Column('transfer_error', sa.String(length=255), nullable=True))
    op.add_column('payments', sa.Column('released_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('payments', sa.Column('dispute_opened_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('payments', sa.Column('dispute_reason', sa.Text(), nullable=True))
    op.add_column('payments', sa.Column('dispute_resolved_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('payments', sa.Column('dispute_resolution', sa.String(length=20), nullable=True))
    op.add_column('payments', sa.Column('stripe_dispute_id', sa.String(length=255), nullable=True))
    op.add_column('payments', sa.Column('stripe_dispute_status', sa.String(length=40), nullable=True))
    # payments released before this migration
    op.execute("UPDATE payments SET released_at = updated_at WHERE status = 'released'")


def downgrade() -> None:
    op.execute("UPDATE payments SET status = 'held' WHERE status = 'disputed' AND released_at IS NULL")
    op.execute("UPDATE payments SET status = 'released' WHERE status = 'disputed'")
    for col in ('stripe_dispute_status', 'stripe_dispute_id', 'dispute_resolution', 'dispute_resolved_at',
                'dispute_reason', 'dispute_opened_at', 'released_at', 'transfer_error', 'transfer_attempt'):
        op.drop_column('payments', col)
    # PostgreSQL cannot drop an enum value; 'disputed' simply stays unused
