"""job_photos table for job listing photos (WebP full + thumbnail, ordered).

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-30 22:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'job_photos',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('job_id', sa.Integer(), nullable=False),
        sa.Column('filename', sa.String(length=120), nullable=False),
        sa.Column('thumb_filename', sa.String(length=120), nullable=False),
        sa.Column('position', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], name='fk_job_photos_job_id_jobs', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name='pk_job_photos'),
        sa.UniqueConstraint('filename', name='uq_job_photos_filename'),
        sa.UniqueConstraint('thumb_filename', name='uq_job_photos_thumb_filename'),
    )
    op.create_index('ix_job_photos_job_id', 'job_photos', ['job_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_job_photos_job_id', table_name='job_photos')
    op.drop_table('job_photos')
