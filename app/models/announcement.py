"""
dwellora — Dedicated Announcements & Read Acknowledgements models.

Separates organization/team Announcements from automatic system Notifications.
"""

from datetime import datetime, timezone
from app.extensions import db
from app.models.mixins import TimestampMixin

ANNOUNCEMENT_CATEGORIES = (
    "general", "event", "holiday", "maintenance", "policy", "safety", "other",
)
ANNOUNCEMENT_PRIORITIES = ("normal", "important", "urgent")
ANNOUNCEMENT_AUDIENCES  = (
    "all_employees", "all_residents", "building", "department", "group",
)


class Announcement(TimestampMixin, db.Model):
    """A broadcast or targeted announcement created by Admin, Manager, or authorized HR."""

    __tablename__ = "announcements"

    id            = db.Column(db.Integer, primary_key=True)
    created_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title                 = db.Column(db.String(200), nullable=False)
    message               = db.Column(db.Text, nullable=False)
    category              = db.Column(db.String(30), nullable=False, default="general", index=True)
    priority              = db.Column(db.String(20), nullable=False, default="normal", index=True)
    target_audience       = db.Column(db.String(30), nullable=False, default="all_residents")
    target_building_id    = db.Column(
        db.Integer,
        db.ForeignKey("buildings.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    target_department     = db.Column(db.String(100), nullable=True)
    target_user_ids       = db.Column(db.Text, nullable=True)   # JSON array for group target
    attachment_path       = db.Column(db.String(300), nullable=True)
    attachment_name       = db.Column(db.String(200), nullable=True)
    publish_at            = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )
    expires_at            = db.Column(db.DateTime(timezone=True), nullable=True, index=True)
    require_acknowledgement = db.Column(db.Boolean, nullable=False, default=False)
    is_published          = db.Column(db.Boolean, nullable=False, default=True, index=True)

    created_by      = db.relationship("User", foreign_keys=[created_by_id])
    target_building = db.relationship("Building", foreign_keys=[target_building_id])
    receipts        = db.relationship(
        "AnnouncementReceipt", back_populates="announcement",
        lazy="dynamic", cascade="all, delete-orphan",
    )

    __table_args__ = (
        db.CheckConstraint(
            "category IN ('general','event','holiday','maintenance','policy','safety','other')",
            name="ck_announcements_category",
        ),
        db.CheckConstraint(
            "priority IN ('normal','important','urgent')",
            name="ck_announcements_priority",
        ),
        db.CheckConstraint(
            "target_audience IN ('all_employees','all_residents','building','department','group')",
            name="ck_announcements_audience",
        ),
    )

    def __repr__(self) -> str:
        return f"<Announcement id={self.id} title={self.title!r} priority={self.priority!r}>"


class AnnouncementReceipt(db.Model):
    """Per-recipient read and acknowledgement tracking for an Announcement."""

    __tablename__ = "announcement_receipts"

    id              = db.Column(db.Integer, primary_key=True)
    announcement_id = db.Column(
        db.Integer,
        db.ForeignKey("announcements.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id         = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    notification_id = db.Column(
        db.Integer,
        db.ForeignKey("notifications.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_read         = db.Column(db.Boolean, nullable=False, default=False, index=True)
    read_at         = db.Column(db.DateTime(timezone=True), nullable=True)
    is_acknowledged = db.Column(db.Boolean, nullable=False, default=False, index=True)
    acknowledged_at = db.Column(db.DateTime(timezone=True), nullable=True)
    sms_sent        = db.Column(db.Boolean, nullable=False, default=False)
    sms_phone       = db.Column(db.String(30), nullable=True)
    sms_sent_at     = db.Column(db.DateTime(timezone=True), nullable=True)
    email_sent      = db.Column(db.Boolean, nullable=False, default=False)
    email_address   = db.Column(db.String(254), nullable=True)
    email_sent_at   = db.Column(db.DateTime(timezone=True), nullable=True)

    announcement = db.relationship("Announcement", back_populates="receipts")
    user         = db.relationship("User", foreign_keys=[user_id])
    notification = db.relationship("Notification", foreign_keys=[notification_id])

    __table_args__ = (
        db.UniqueConstraint("announcement_id", "user_id", name="uq_announcement_receipt_user"),
    )

    def __repr__(self) -> str:
        return f"<AnnouncementReceipt ann={self.announcement_id} user={self.user_id} ack={self.is_acknowledged}>"
