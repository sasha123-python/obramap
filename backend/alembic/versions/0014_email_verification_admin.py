"""email verification (tokens, pending email change) + admin disputes page (append-only journal, Stripe
dispute deadline, webhook events linked to payments)

Existing accounts are marked verified: they were created before verification existed and have been in use.

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-29 22:00:00
"""
from alembic import op
import sqlalchemy as sa

ADMIN_ACTIONS_IMMUTABLE = [
    """CREATE OR REPLACE FUNCTION admin_actions_immutable() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'admin_actions is append-only'; END $$ LANGUAGE plpgsql""",
    """CREATE TRIGGER admin_actions_no_change BEFORE UPDATE OR DELETE ON admin_actions
FOR EACH ROW EXECUTE FUNCTION admin_actions_immutable()""",
]

revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('email_verified_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('users', sa.Column('pending_email', sa.String(length=254), nullable=True))
    op.execute("UPDATE users SET email_verified_at = COALESCE(created_at, now()) WHERE deleted_at IS NULL")
    op.create_table(
        'email_tokens',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('purpose', sa.String(length=10), nullable=False),
        sa.Column('email', sa.String(length=254), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_email_tokens_user_id_users', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name='pk_email_tokens'),
        sa.UniqueConstraint('token_hash', name='uq_email_tokens_token_hash'),
    )
    op.create_index('ix_email_tokens_user_id', 'email_tokens', ['user_id'])

    op.add_column('payments', sa.Column('stripe_dispute_reason', sa.String(length=40), nullable=True))
    op.add_column('payments', sa.Column('stripe_dispute_due_by', sa.DateTime(timezone=True), nullable=True))
    op.add_column('stripe_events', sa.Column('payment_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_stripe_events_payment_id_payments', 'stripe_events', 'payments', ['payment_id'], ['id'],
                          ondelete='SET NULL')
    op.create_index('ix_stripe_events_payment_id', 'stripe_events', ['payment_id'])

    op.create_table(
        'admin_actions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('admin_id', sa.Integer(), nullable=False),
        sa.Column('admin_email', sa.String(length=254), nullable=False),
        sa.Column('action', sa.String(length=30), nullable=False),
        sa.Column('payment_id', sa.Integer(), nullable=True),
        sa.Column('amount_cents', sa.Integer(), nullable=True),
        sa.Column('comment', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['admin_id'], ['users.id'], name='fk_admin_actions_admin_id_users', ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['payment_id'], ['payments.id'], name='fk_admin_actions_payment_id_payments',
                                ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name='pk_admin_actions'),
    )
    op.create_index('ix_admin_actions_admin_id', 'admin_actions', ['admin_id'])
    op.create_index('ix_admin_actions_payment_id', 'admin_actions', ['payment_id'])
    for sql in ADMIN_ACTIONS_IMMUTABLE:
        op.execute(sql)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS admin_actions_no_change ON admin_actions")
    op.execute("DROP FUNCTION IF EXISTS admin_actions_immutable()")
    op.drop_index('ix_admin_actions_payment_id', table_name='admin_actions')
    op.drop_index('ix_admin_actions_admin_id', table_name='admin_actions')
    op.drop_table('admin_actions')
    op.drop_index('ix_stripe_events_payment_id', table_name='stripe_events')
    op.drop_constraint('fk_stripe_events_payment_id_payments', 'stripe_events', type_='foreignkey')
    op.drop_column('stripe_events', 'payment_id')
    op.drop_column('payments', 'stripe_dispute_due_by')
    op.drop_column('payments', 'stripe_dispute_reason')
    op.drop_index('ix_email_tokens_user_id', table_name='email_tokens')
    op.drop_table('email_tokens')
    op.drop_column('users', 'pending_email')
    op.drop_column('users', 'email_verified_at')
