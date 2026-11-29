"""user privacy: terms consent, newsletter, email notification settings, account deletion, JWT revocation

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-29 19:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('terms_version', sa.String(length=20), nullable=True))
    op.add_column('users', sa.Column('terms_accepted_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('users', sa.Column('newsletter', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('users', sa.Column('notify_messages', sa.Boolean(), server_default='true', nullable=False))
    op.add_column('users', sa.Column('notify_reminders', sa.Boolean(), server_default='true', nullable=False))
    op.add_column('users', sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('users', sa.Column('token_version', sa.Integer(), server_default='0', nullable=False))
    op.create_table(
        'revoked_tokens',
        sa.Column('jti', sa.String(length=64), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('jti', name='pk_revoked_tokens'),
    )
    op.create_index('ix_revoked_tokens_expires_at', 'revoked_tokens', ['expires_at'])


def downgrade() -> None:
    op.drop_index('ix_revoked_tokens_expires_at', table_name='revoked_tokens')
    op.drop_table('revoked_tokens')
    op.drop_column('users', 'token_version')
    for col in ('deleted_at', 'notify_reminders', 'notify_messages', 'newsletter', 'terms_accepted_at', 'terms_version'):
        op.drop_column('users', col)
