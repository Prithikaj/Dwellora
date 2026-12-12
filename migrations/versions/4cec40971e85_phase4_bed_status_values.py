"""phase4_bed_status_values

Replace the beds check constraint to support the full Phase 4 bed status set:
  available | occupied | under_maintenance | reserved

Revision ID: 4cec40971e85
Revises: c2f65c82c696
Create Date: 2026-12-12 09:33:15.841029
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = '4cec40971e85'
down_revision = 'c2f65c82c696'
branch_labels = None
depends_on = None


def upgrade():
    # Drop old constraint (available | maintenance | retired)
    op.drop_constraint('ck_beds_status', 'beds', type_='check')

    # Add new constraint with Phase 4 values
    op.create_check_constraint(
        'ck_beds_status',
        'beds',
        "status IN ('available','occupied','under_maintenance','reserved')",
    )

    # Set any existing rows that had 'maintenance' or 'retired' to 'under_maintenance'
    op.execute(
        "UPDATE beds SET status = 'under_maintenance' "
        "WHERE status IN ('maintenance', 'retired')"
    )


def downgrade():
    # Restore original constraint
    op.drop_constraint('ck_beds_status', 'beds', type_='check')
    op.create_check_constraint(
        'ck_beds_status',
        'beds',
        "status IN ('available','maintenance','retired')",
    )
    # Map new statuses back to old ones
    op.execute(
        "UPDATE beds SET status = 'maintenance' "
        "WHERE status IN ('occupied','under_maintenance','reserved')"
    )
