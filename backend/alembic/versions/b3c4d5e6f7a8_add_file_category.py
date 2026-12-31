"""add file_category column to audio_files

Revision ID: b3c4d5e6f7a8
Revises: c2d3f7e1df50
Create Date: 2026-02-18 00:00:00.000000
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = 'b3c4d5e6f7a8'
down_revision: Union[str, None] = 'c2d3f7e1df50'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'audio_files',
        sa.Column('file_category', sa.String(20), server_default='audio', nullable=False),
    )


def downgrade() -> None:
    op.drop_column('audio_files', 'file_category')
