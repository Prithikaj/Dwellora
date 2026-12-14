"""Add SMS delivery tracking columns to announcement_receipts

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-14 12:45:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "announcement_receipts",
        sa.Column("sms_sent", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("announcement_receipts", sa.Column("sms_phone", sa.String(length=30), nullable=True))
    op.add_column("announcement_receipts", sa.Column("sms_sent_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("announcement_receipts", "sms_sent_at")
    op.drop_column("announcement_receipts", "sms_phone")
    op.drop_column("announcement_receipts", "sms_sent")
