"""
dwellora — SQLAlchemy model mixins.

Shared columns and behaviours reused across models.
"""

from datetime import datetime, timezone
from app.extensions import db


class TimestampMixin:
    """Adds created_at and updated_at columns with automatic population."""

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class SoftDeleteMixin:
    """Adds is_deleted flag for soft deletes."""

    is_deleted = db.Column(db.Boolean, nullable=False, default=False, index=True)
