"""Add email delivery tracking columns to announcement_receipts

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-14 13:55:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "e5f6a7b8c9d0"
down_revision = "d4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "announcement_receipts",
        sa.Column("email_sent", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("announcement_receipts", sa.Column("email_address", sa.String(length=254), nullable=True))
    op.add_column("announcement_receipts", sa.Column("email_sent_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("announcement_receipts", "email_sent_at")
    op.drop_column("announcement_receipts", "email_address")
    op.drop_column("announcement_receipts", "email_sent")
