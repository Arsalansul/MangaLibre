"""track source-owned title metadata

Revision ID: e81c5a7b9d20
Revises: d47b1c9e3f28
"""

import sqlalchemy as sa
from alembic import op


revision = "e81c5a7b9d20"
down_revision = "d47b1c9e3f28"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("source_title_mappings", sa.Column("metadata_snapshot", sa.JSON(), nullable=True))
    op.add_column("source_title_mappings", sa.Column("metadata_refreshed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("source_title_mappings", "metadata_refreshed_at")
    op.drop_column("source_title_mappings", "metadata_snapshot")
