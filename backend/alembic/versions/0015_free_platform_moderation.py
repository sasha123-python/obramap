"""free platform (drop Stripe/payments tables & columns) + moderation (reports, warnings, ban, admin journal)

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-30 20:30:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Moderation fields on users
    op.add_column('users', sa.Column('warnings_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('users', sa.Column('banned_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('users', sa.Column('ban_reason', sa.Text(), nullable=True))

    # 2. Unified reports table (replaces chat_reports)
    op.create_table(
        'reports',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('reporter_id', sa.Integer(), nullable=False),
        sa.Column('reported_user_id', sa.Integer(), nullable=False),
        sa.Column('target_type', sa.String(length=20), nullable=False),
        sa.Column('conversation_id', sa.Integer(), nullable=True),
        sa.Column('job_id', sa.Integer(), nullable=True),
        sa.Column('reason', sa.String(length=30), nullable=False),
        sa.Column('comment', sa.Text(), nullable=False, server_default=''),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='open'),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resolved_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['reporter_id'], ['users.id'], name='fk_reports_reporter_id_users', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['reported_user_id'], ['users.id'], name='fk_reports_reported_user_id_users', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], name='fk_reports_conversation_id_conversations', ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], name='fk_reports_job_id_jobs', ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['resolved_by'], ['users.id'], name='fk_reports_resolved_by_users', ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name='pk_reports'),
    )
    op.create_index('ix_reports_reporter_id', 'reports', ['reporter_id'])
    op.create_index('ix_reports_reported_user_id', 'reports', ['reported_user_id'])
    op.create_index('ix_reports_conversation_id', 'reports', ['conversation_id'])
    op.create_index('ix_reports_job_id', 'reports', ['job_id'])
    op.create_index('ix_reports_status', 'reports', ['status'])

    # Carry over any existing chat_reports rows before dropping chat_reports
    op.execute("""
        INSERT INTO reports (reporter_id, reported_user_id, target_type, conversation_id, job_id, reason, comment, status, created_at)
        SELECT cr.reporter_id,
               CASE WHEN c.client_id = cr.reporter_id THEN c.contractor_id ELSE c.client_id END,
               'chat', cr.conversation_id, c.job_id, 'other', cr.reason, 'open', cr.created_at
        FROM chat_reports cr
        JOIN conversations c ON c.id = cr.conversation_id
    """)
    op.drop_table('chat_reports')

    # 3. User warnings (3 active → automatic permanent ban)
    op.create_table(
        'user_warnings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('admin_id', sa.Integer(), nullable=False),
        sa.Column('report_id', sa.Integer(), nullable=True),
        sa.Column('reason', sa.String(length=30), nullable=False),
        sa.Column('comment', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_by', sa.Integer(), nullable=True),
        sa.Column('revoke_comment', sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_user_warnings_user_id_users', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['admin_id'], ['users.id'], name='fk_user_warnings_admin_id_users', ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['report_id'], ['reports.id'], name='fk_user_warnings_report_id_reports', ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['revoked_by'], ['users.id'], name='fk_user_warnings_revoked_by_users', ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name='pk_user_warnings'),
    )
    op.create_index('ix_user_warnings_user_id', 'user_warnings', ['user_id'])
    op.create_index('ix_user_warnings_report_id', 'user_warnings', ['report_id'])

    # 4. Update append-only admin_actions (drop payment columns, add moderation columns)
    op.drop_constraint('fk_admin_actions_payment_id_payments', 'admin_actions', type_='foreignkey')
    op.drop_index('ix_admin_actions_payment_id', table_name='admin_actions')
    op.drop_column('admin_actions', 'payment_id')
    op.drop_column('admin_actions', 'amount_cents')
    op.add_column('admin_actions', sa.Column('target_user_id', sa.Integer(), nullable=True))
    op.add_column('admin_actions', sa.Column('report_id', sa.Integer(), nullable=True))
    op.add_column('admin_actions', sa.Column('reason', sa.String(length=40), nullable=True))
    op.create_foreign_key('fk_admin_actions_target_user_id_users', 'admin_actions', 'users',
                          ['target_user_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key('fk_admin_actions_report_id_reports', 'admin_actions', 'reports',
                          ['report_id'], ['id'], ondelete='SET NULL')
    op.create_index('ix_admin_actions_target_user_id', 'admin_actions', ['target_user_id'])
    op.create_index('ix_admin_actions_report_id', 'admin_actions', ['report_id'])

    # 5. Drop Stripe & payments tables and columns
    op.drop_table('stripe_events')
    op.drop_table('payments')
    sa.Enum(name='payment_status').drop(op.get_bind(), checkfirst=True)
    op.drop_column('contractor_profiles', 'stripe_account_id')
    op.drop_column('contractor_profiles', 'payouts_enabled')


def downgrade() -> None:
    raise NotImplementedError("Downgrade from free-platform migration 0015 is not supported; restore from pg_dump backup.")
