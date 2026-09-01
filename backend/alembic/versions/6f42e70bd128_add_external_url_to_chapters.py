"""add external URL to chapters

Revision ID: 6f42e70bd128
Revises: 28e7bcdea787
"""
from alembic import op
import sqlalchemy as sa


revision = "6f42e70bd128"
down_revision = "28e7bcdea787"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chapters", sa.Column("external_url", sa.String(), nullable=True))


def downgrade():
    op.drop_column("chapters", "external_url")
