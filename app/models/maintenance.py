"""
dwellora — Maintenance models.

Models:
  Technician            — maintenance staff profile
  MaintenanceRequest    — submitted by resident or manager
  MaintenanceAssignment — links request to technician
  MaintenanceHistory    — immutable audit trail per status change
"""

from datetime import datetime, timezone
from app.extensions import db
from app.models.mixins import TimestampMixin

MAINTENANCE_CATEGORIES = (
    "electrical", "plumbing", "hvac", "furniture",
    "appliance", "cleaning", "structural", "other",
)
MAINTENANCE_PRIORITIES = ("low", "medium", "high", "urgent")
MAINTENANCE_STATUSES   = ("open", "assigned", "in_progress", "resolved", "closed", "cancelled", "reopened")
ASSIGNMENT_STATUSES    = ("assigned", "accepted", "in_progress", "completed", "reassigned")
TECHNICIAN_AVAILABILITY = ("available", "busy", "off_duty")


# =========================================================================== #
# Technician                                                                   #
# =========================================================================== #

class Technician(TimestampMixin, db.Model):
    """Maintenance technician / contractor (Directory & Assignment model, not a login role)."""

    __tablename__ = "technicians"

    id                  = db.Column(db.Integer, primary_key=True)
    full_name           = db.Column(db.String(150), nullable=False)
    phone               = db.Column(db.String(30),  nullable=True)
    email               = db.Column(db.String(254), nullable=True, unique=True)
    speciality          = db.Column(db.String(150), nullable=True)   # e.g. "electrical, plumbing"
    assigned_buildings  = db.Column(db.String(300), nullable=True)   # e.g. "Building A, Building B"
    availability_status = db.Column(db.String(20),  nullable=False, default="available", index=True)
    is_active           = db.Column(db.Boolean,     nullable=False, default=True, index=True)

    __table_args__ = (
        db.CheckConstraint(
            "availability_status IN ('available','busy','off_duty')",
            name="ck_technicians_availability",
        ),
    )

    # Relationships
    assignments = db.relationship(
        "MaintenanceAssignment", back_populates="technician", lazy="dynamic"
    )

    def __repr__(self) -> str:
        return f"<Technician id={self.id} name={self.full_name!r}>"


# =========================================================================== #
# MaintenanceRequest                                                           #
# =========================================================================== #

class MaintenanceRequest(TimestampMixin, db.Model):
    """A maintenance issue reported by a resident or manager."""

    __tablename__ = "maintenance_requests"

    id          = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    room_id     = db.Column(
        db.Integer,
        db.ForeignKey("rooms.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    category    = db.Column(db.String(30),  nullable=False, default="other", index=True)
    description = db.Column(db.Text,         nullable=False)
    priority    = db.Column(db.String(10),   nullable=False, default="medium", index=True)
    status      = db.Column(db.String(20),   nullable=False, default="open",   index=True)
    image_path  = db.Column(db.String(300),  nullable=True)
    resolved_at = db.Column(db.DateTime(timezone=True), nullable=True)

    # Relationships
    employee    = db.relationship("Employee", back_populates="maintenance_requests")
    room        = db.relationship("Room",     back_populates="maintenance_requests")
    assignments = db.relationship(
        "MaintenanceAssignment", back_populates="request",
        lazy="dynamic", cascade="all, delete-orphan",
    )
    history = db.relationship(
        "MaintenanceHistory", back_populates="request",
        lazy="dynamic", cascade="all, delete-orphan",
    )

    __table_args__ = (
        db.CheckConstraint(
            "category IN ('electrical','plumbing','hvac','furniture',"
            "'appliance','cleaning','structural','other')",
            name="ck_maint_requests_category",
        ),
        db.CheckConstraint(
            "priority IN ('low','medium','high','urgent')",
            name="ck_maint_requests_priority",
        ),
        db.CheckConstraint(
            "status IN ('open','assigned','in_progress','resolved','closed','cancelled','reopened')",
            name="ck_maint_requests_status",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<MaintenanceRequest id={self.id} "
            f"category={self.category!r} status={self.status!r}>"
        )


# =========================================================================== #
# MaintenanceAssignment                                                        #
# =========================================================================== #

class MaintenanceAssignment(TimestampMixin, db.Model):
    """Links a maintenance request to a technician."""

    __tablename__ = "maintenance_assignments"

    id             = db.Column(db.Integer, primary_key=True)
    request_id     = db.Column(
        db.Integer,
        db.ForeignKey("maintenance_requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    technician_id  = db.Column(
        db.Integer,
        db.ForeignKey("technicians.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    assigned_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    status         = db.Column(db.String(20), nullable=False, default="assigned", index=True)
    notes          = db.Column(db.Text,        nullable=True)
    scheduled_at   = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at   = db.Column(db.DateTime(timezone=True), nullable=True)

    # Relationships
    request     = db.relationship("MaintenanceRequest", back_populates="assignments")
    technician  = db.relationship("Technician",         back_populates="assignments")
    assigned_by = db.relationship("User",               foreign_keys=[assigned_by_id])

    __table_args__ = (
        db.CheckConstraint(
            "status IN ('assigned','accepted','in_progress','completed','reassigned')",
            name="ck_maint_assignments_status",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<MaintenanceAssignment request={self.request_id} "
            f"tech={self.technician_id} status={self.status!r}>"
        )


# =========================================================================== #
# MaintenanceHistory                                                           #
# =========================================================================== #

class MaintenanceHistory(db.Model):
    """Immutable audit trail for maintenance request status changes."""

    __tablename__ = "maintenance_history"

    id            = db.Column(db.Integer, primary_key=True)
    request_id    = db.Column(
        db.Integer,
        db.ForeignKey("maintenance_requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    old_status    = db.Column(db.String(20), nullable=True)
    new_status    = db.Column(db.String(20), nullable=False)
    changed_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    notes      = db.Column(db.Text, nullable=True)
    changed_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )

    # Relationships
    request    = db.relationship("MaintenanceRequest", back_populates="history")
    changed_by = db.relationship("User", foreign_keys=[changed_by_id])

    def __repr__(self) -> str:
        return (
            f"<MaintenanceHistory request={self.request_id} "
            f"{self.old_status!r}→{self.new_status!r}>"
        )
