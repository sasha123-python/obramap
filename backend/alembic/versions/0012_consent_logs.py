"""cookie consent log (proof of consent for logged-in users)

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-29 18:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'consent_logs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL',
                                                         name='fk_consent_logs_user_id_users'), nullable=True),
        sa.Column('policy_version', sa.String(length=20), nullable=False),
        sa.Column('categories', sa.ARRAY(sa.String(length=20)), nullable=False),
        sa.Column('consented_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('user_agent', sa.String(length=255), nullable=True),
        sa.Column('ip_truncated', sa.String(length=45), nullable=True),
        sa.PrimaryKeyConstraint('id', name='pk_consent_logs'),
    )
    op.create_index('ix_consent_logs_user_id', 'consent_logs', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_consent_logs_user_id', table_name='consent_logs')
    op.drop_table('consent_logs')
