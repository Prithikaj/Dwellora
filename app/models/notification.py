"""
dwellora — Notification model.

In-app notifications for all roles.
Examples: allocation approved, maintenance resolved,
          rent statement issued, document expiring.
"""

from datetime import datetime, timezone
from app.extensions import db

NOTIFICATION_TYPES = (
    "allocation", "maintenance", "billing",
    "document", "system", "general",
)


class Notification(db.Model):
    """An in-app notification for a user."""

    __tablename__ = "notifications"

    id          = db.Column(db.Integer, primary_key=True)
    user_id     = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title       = db.Column(db.String(200), nullable=False)
    message     = db.Column(db.Text,         nullable=False)
    notif_type  = db.Column(db.String(20),   nullable=False, default="general", index=True)
    is_read     = db.Column(db.Boolean,      nullable=False, default=False, index=True)
    link_url    = db.Column(db.String(300),  nullable=True)
    created_at  = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )
    read_at     = db.Column(db.DateTime(timezone=True), nullable=True)

    # Relationships
    user = db.relationship("User", back_populates="notifications")

    __table_args__ = (
        db.CheckConstraint(
            "notif_type IN ('allocation','maintenance','billing',"
            "'document','system','general')",
            name="ck_notifications_type",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<Notification user={self.user_id} "
            f"type={self.notif_type!r} read={self.is_read}>"
        )
