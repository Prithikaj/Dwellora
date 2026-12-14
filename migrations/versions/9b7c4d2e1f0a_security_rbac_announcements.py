"""security_rbac_announcements

Add can_announce permission, building metadata fields, manager_buildings
mapping, and dedicated announcements / announcement_receipts tables.

Revision ID: 9b7c4d2e1f0a
Revises: 28ed45aeb68b
Create Date: 2026-12-14
"""
from alembic import op
import sqlalchemy as sa

revision      = '9b7c4d2e1f0a'
down_revision = '28ed45aeb68b'
branch_labels = None
depends_on    = None


def upgrade():
    op.add_column(
        'users',
        sa.Column('can_announce', sa.Boolean(), nullable=False, server_default=sa.text('false')),
    )

    op.add_column('buildings', sa.Column('building_code', sa.String(length=40), nullable=True))
    op.add_column('buildings', sa.Column('building_type', sa.String(length=30), nullable=True))
    op.add_column('buildings', sa.Column('total_floors', sa.Integer(), nullable=True))
    op.add_column('buildings', sa.Column('capacity', sa.Integer(), nullable=True))
    op.add_column('buildings', sa.Column('amenities', sa.Text(), nullable=True))
    op.create_unique_constraint('uq_buildings_building_code', 'buildings', ['building_code'])

    op.create_table(
        'manager_buildings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('building_id', sa.Integer(), sa.ForeignKey('buildings.id', ondelete='CASCADE'), nullable=False),
        sa.UniqueConstraint('user_id', 'building_id', name='uq_manager_building'),
    )
    op.create_index('ix_manager_buildings_user_id', 'manager_buildings', ['user_id'])
    op.create_index('ix_manager_buildings_building_id', 'manager_buildings', ['building_id'])

    op.create_table(
        'announcements',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('category', sa.String(length=30), nullable=False, server_default='general'),
        sa.Column('priority', sa.String(length=20), nullable=False, server_default='normal'),
        sa.Column('target_audience', sa.String(length=30), nullable=False, server_default='all_residents'),
        sa.Column('target_building_id', sa.Integer(), sa.ForeignKey('buildings.id', ondelete='SET NULL'), nullable=True),
        sa.Column('target_department', sa.String(length=100), nullable=True),
        sa.Column('target_user_ids', sa.Text(), nullable=True),
        sa.Column('attachment_path', sa.String(length=300), nullable=True),
        sa.Column('attachment_name', sa.String(length=200), nullable=True),
        sa.Column('publish_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('require_acknowledgement', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('is_published', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "category IN ('general','event','holiday','maintenance','policy','safety','other')",
            name='ck_announcements_category',
        ),
        sa.CheckConstraint(
            "priority IN ('normal','important','urgent')",
            name='ck_announcements_priority',
        ),
        sa.CheckConstraint(
            "target_audience IN ('all_employees','all_residents','building','department','group')",
            name='ck_announcements_audience',
        ),
    )
    op.create_index('ix_announcements_created_by_id', 'announcements', ['created_by_id'])
    op.create_index('ix_announcements_category', 'announcements', ['category'])
    op.create_index('ix_announcements_priority', 'announcements', ['priority'])
    op.create_index('ix_announcements_publish_at', 'announcements', ['publish_at'])
    op.create_index('ix_announcements_expires_at', 'announcements', ['expires_at'])
    op.create_index('ix_announcements_is_published', 'announcements', ['is_published'])

    op.create_table(
        'announcement_receipts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('announcement_id', sa.Integer(), sa.ForeignKey('announcements.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('notification_id', sa.Integer(), sa.ForeignKey('notifications.id', ondelete='SET NULL'), nullable=True),
        sa.Column('is_read', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('is_acknowledged', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('acknowledged_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('announcement_id', 'user_id', name='uq_announcement_receipt_user'),
    )
    op.create_index('ix_announcement_receipts_announcement_id', 'announcement_receipts', ['announcement_id'])
    op.create_index('ix_announcement_receipts_user_id', 'announcement_receipts', ['user_id'])
    op.create_index('ix_announcement_receipts_is_read', 'announcement_receipts', ['is_read'])
    op.create_index('ix_announcement_receipts_is_acknowledged', 'announcement_receipts', ['is_acknowledged'])


def downgrade():
    op.drop_table('announcement_receipts')
    op.drop_table('announcements')
    op.drop_table('manager_buildings')
    op.drop_constraint('uq_buildings_building_code', 'buildings', type_='unique')
    op.drop_column('buildings', 'amenities')
    op.drop_column('buildings', 'capacity')
    op.drop_column('buildings', 'total_floors')
    op.drop_column('buildings', 'building_type')
    op.drop_column('buildings', 'building_code')
    op.drop_column('users', 'can_announce')
