"""add name column to chapters

Revision ID: 28e7bcdea787
Revises: 0001
Create Date: 2026-08-27 05:15:39.608793
"""
from alembic import op
import sqlalchemy as sa


revision = '28e7bcdea787'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('chapters', sa.Column('name', sa.String(), nullable=True))
    op.add_column('chapters', sa.Column('rating', sa.Float(), nullable=True, server_default='0'))


def downgrade():
    op.drop_column('chapters', 'rating')
    op.drop_column('chapters', 'name')
