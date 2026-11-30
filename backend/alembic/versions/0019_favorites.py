"""Create favorites table (saved contractors & jobs per user).

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-30 22:50:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'favorites',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('target_type', sa.String(length=20), nullable=False),
        sa.Column('target_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_favorites_user_id_users', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name='pk_favorites'),
        sa.UniqueConstraint('user_id', 'target_type', 'target_id', name='uq_favorites_user_target'),
    )
    op.create_index('ix_favorites_user_id', 'favorites', ['user_id'], unique=False)
    op.create_index('ix_favorites_target_id', 'favorites', ['target_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_favorites_target_id', table_name='favorites')
    op.drop_index('ix_favorites_user_id', table_name='favorites')
    op.drop_table('favorites')
