"""Add technician directory fields (assigned_buildings, availability_status)

Revision ID: c3d4e5f6a7b8
Revises: 9b7c4d2e1f0a
Create Date: 2026-12-14 11:05:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "c3d4e5f6a7b8"
down_revision = "9b7c4d2e1f0a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("technicians", sa.Column("assigned_buildings", sa.String(length=300), nullable=True))
    op.add_column(
        "technicians",
        sa.Column("availability_status", sa.String(length=20), nullable=False, server_default="available"),
    )
    op.alter_column("technicians", "speciality", type_=sa.String(length=150), existing_type=sa.String(length=100))
    op.create_index("ix_technicians_availability_status", "technicians", ["availability_status"])
    op.create_check_constraint(
        "ck_technicians_availability",
        "technicians",
        "availability_status IN ('available','busy','off_duty')",
    )


def downgrade():
    op.drop_constraint("ck_technicians_availability", "technicians", type_="check")
    op.drop_index("ix_technicians_availability_status", table_name="technicians")
    op.alter_column("technicians", "speciality", type_=sa.String(length=100), existing_type=sa.String(length=150))
    op.drop_column("technicians", "availability_status")
    op.drop_column("technicians", "assigned_buildings")
