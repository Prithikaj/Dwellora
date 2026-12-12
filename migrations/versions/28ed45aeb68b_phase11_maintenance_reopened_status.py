"""phase11_maintenance_reopened_status

Add 'reopened' to the maintenance_requests status check constraint.

Revision ID: 28ed45aeb68b
Revises: 4cec40971e85
Create Date: 2026-12-12
"""
from alembic import op

revision      = '28ed45aeb68b'
down_revision = '4cec40971e85'
branch_labels = None
depends_on    = None


def upgrade():
    op.drop_constraint('ck_maint_requests_status', 'maintenance_requests', type_='check')
    op.create_check_constraint(
        'ck_maint_requests_status',
        'maintenance_requests',
        "status IN ('open','assigned','in_progress','resolved','closed','cancelled','reopened')",
    )


def downgrade():
    op.drop_constraint('ck_maint_requests_status', 'maintenance_requests', type_='check')
    op.create_check_constraint(
        'ck_maint_requests_status',
        'maintenance_requests',
        "status IN ('open','assigned','in_progress','resolved','closed','cancelled')",
    )
