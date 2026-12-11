"""
dwellora — Allocation models.

Models:
  AllocationRequest   — employee request (pending → approved/rejected)
  Allocation          — confirmed occupancy record (the source of truth for availability)
  AllocationHistory   — immutable audit trail of every allocation state change

OVERLAP PREVENTION
------------------
A PostgreSQL exclusion constraint on the allocations table prevents two
*active* allocations for the same bed from overlapping in time:

    EXCLUDE USING gist (
        bed_id  WITH =,
        daterange(check_in_date, check_out_date, '[)') WITH &&
    )
    WHERE (status IN ('confirmed', 'checked_in'))

This is enforced at the database level.  Application code also validates
before inserting, but the DB constraint is the definitive guard.

Requires the btree_gist PostgreSQL extension (included in dwellora migration).
"""

from datetime import datetime, timezone
from app.extensions import db
from app.models.mixins import TimestampMixin

REQUEST_STATUSES    = ("pending", "approved", "rejected", "cancelled")
ALLOCATION_STATUSES = ("confirmed", "checked_in", "checked_out", "cancelled")


# =========================================================================== #
# AllocationRequest                                                            #
# =========================================================================== #

class AllocationRequest(TimestampMixin, db.Model):
    """
    An employee's request for accommodation.
    Goes through: pending → approved (→ creates Allocation) | rejected | cancelled.
    """

    __tablename__ = "allocation_requests"

    id                   = db.Column(db.Integer, primary_key=True)
    employee_id          = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    preferred_building_id = db.Column(
        db.Integer,
        db.ForeignKey("buildings.id", ondelete="SET NULL"),
        nullable=True,
    )
    requested_room_type   = db.Column(db.String(20),  nullable=True)
    requested_check_in    = db.Column(db.Date,         nullable=True)
    requested_check_out   = db.Column(db.Date,         nullable=True)
    preferences           = db.Column(db.Text,         nullable=True)  # free-text notes
    requested_bed_id      = db.Column(
        db.Integer,
        db.ForeignKey("beds.id", ondelete="SET NULL"),
        nullable=True,
    )

    status            = db.Column(db.String(20), nullable=False, default="pending", index=True)
    manager_id        = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    rejection_reason  = db.Column(db.Text, nullable=True)
    reviewed_at       = db.Column(db.DateTime(timezone=True), nullable=True)

    # Relationships
    employee           = db.relationship("Employee",  back_populates="allocation_requests")
    preferred_building = db.relationship("Building",  foreign_keys=[preferred_building_id])
    requested_bed      = db.relationship("Bed",       foreign_keys=[requested_bed_id], back_populates="allocation_requests")
    reviewed_by        = db.relationship("User",      foreign_keys=[manager_id])

    __table_args__ = (
        db.CheckConstraint(
            "status IN ('pending','approved','rejected','cancelled')",
            name="ck_alloc_requests_status",
        ),
        db.CheckConstraint(
            "requested_check_out IS NULL OR requested_check_in IS NULL "
            "OR requested_check_out >= requested_check_in",
            name="ck_alloc_requests_dates",
        ),
    )

    def __repr__(self) -> str:
        return f"<AllocationRequest id={self.id} employee={self.employee_id} status={self.status!r}>"


# =========================================================================== #
# Allocation                                                                   #
# =========================================================================== #

class Allocation(TimestampMixin, db.Model):
    """
    A confirmed bed allocation — the source of truth for occupancy.

    The PostgreSQL exclusion constraint (applied via raw DDL in migration)
    prevents overlapping active allocations for the same bed:

        EXCLUDE USING gist (
            bed_id WITH =,
            daterange(check_in_date, check_out_date, '[)') WITH &&
        )
        WHERE (status IN ('confirmed', 'checked_in'))
    """

    __tablename__ = "allocations"

    id              = db.Column(db.Integer, primary_key=True)
    employee_id     = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    bed_id          = db.Column(
        db.Integer,
        db.ForeignKey("beds.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    check_in_date   = db.Column(db.Date, nullable=False)
    check_out_date  = db.Column(db.Date, nullable=True)   # NULL = indefinite / open-ended

    actual_check_in  = db.Column(db.DateTime(timezone=True), nullable=True)
    actual_check_out = db.Column(db.DateTime(timezone=True), nullable=True)

    status      = db.Column(db.String(20), nullable=False, default="confirmed", index=True)
    approved_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Relationships
    employee   = db.relationship("Employee", back_populates="allocations")
    bed        = db.relationship("Bed",      back_populates="allocations")
    approver   = db.relationship("User",     foreign_keys=[approved_by])
    history    = db.relationship(
        "AllocationHistory", back_populates="allocation", lazy="dynamic",
        cascade="all, delete-orphan",
    )
    inventory_handovers = db.relationship(
        "InventoryHandover", back_populates="allocation", lazy="dynamic",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        db.CheckConstraint(
            "status IN ('confirmed','checked_in','checked_out','cancelled')",
            name="ck_allocations_status",
        ),
        db.CheckConstraint(
            "check_out_date IS NULL OR check_out_date >= check_in_date",
            name="ck_allocations_dates",
        ),
    )
    # NOTE: The gist exclusion constraint is added via raw SQL in the Alembic migration.

    def __repr__(self) -> str:
        return (
            f"<Allocation id={self.id} employee={self.employee_id} "
            f"bed={self.bed_id} status={self.status!r}>"
        )


# =========================================================================== #
# AllocationHistory                                                            #
# =========================================================================== #

class AllocationHistory(db.Model):
    """
    Immutable audit trail — one row per allocation status change.
    Never updated; only inserted.
    """

    __tablename__ = "allocation_history"

    id            = db.Column(db.Integer, primary_key=True)
    allocation_id = db.Column(
        db.Integer,
        db.ForeignKey("allocations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    employee_id   = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    bed_id        = db.Column(db.Integer, nullable=True)   # snapshot — no FK needed
    old_status    = db.Column(db.String(20), nullable=True)
    new_status    = db.Column(db.String(20), nullable=False)
    changed_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    notes         = db.Column(db.Text, nullable=True)
    changed_at    = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )

    # Relationships
    allocation = db.relationship("Allocation", back_populates="history")
    employee   = db.relationship("Employee",   back_populates="allocation_history")
    changed_by = db.relationship("User",       foreign_keys=[changed_by_id])

    def __repr__(self) -> str:
        return (
            f"<AllocationHistory alloc={self.allocation_id} "
            f"{self.old_status!r}→{self.new_status!r}>"
        )
