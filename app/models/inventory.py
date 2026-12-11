"""
dwellora — InventoryHandover model.

Records items issued to a resident at check-in and returned at check-out.
Examples: room key, locker key, mattress, pillow, bedsheet set.
"""

from datetime import datetime, timezone
from app.extensions import db

CONDITION_VALUES = ("good", "fair", "damaged", "missing")


class InventoryHandover(db.Model):
    """One row per item handed over or returned for an allocation."""

    __tablename__ = "inventory_handovers"

    id              = db.Column(db.Integer, primary_key=True)
    allocation_id   = db.Column(
        db.Integer,
        db.ForeignKey("allocations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    employee_id     = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    item_name       = db.Column(db.String(100), nullable=False)
    quantity        = db.Column(db.Integer,     nullable=False, default=1)

    # Handover
    condition_at_handover = db.Column(db.String(20), nullable=True)
    handover_date         = db.Column(db.Date,        nullable=True)
    handover_notes        = db.Column(db.Text,         nullable=True)
    resident_acknowledged = db.Column(db.Boolean,      nullable=False, default=False)

    # Return
    condition_at_return   = db.Column(db.String(20), nullable=True)
    return_date           = db.Column(db.Date,        nullable=True)
    return_notes          = db.Column(db.Text,         nullable=True)

    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    # Relationships
    allocation = db.relationship("Allocation", back_populates="inventory_handovers")
    employee   = db.relationship("Employee",   back_populates="inventory_handovers")

    __table_args__ = (
        db.CheckConstraint(
            "quantity >= 1",
            name="ck_inventory_quantity_positive",
        ),
        db.CheckConstraint(
            "condition_at_handover IS NULL OR "
            "condition_at_handover IN ('good','fair','damaged','missing')",
            name="ck_inventory_condition_handover",
        ),
        db.CheckConstraint(
            "condition_at_return IS NULL OR "
            "condition_at_return IN ('good','fair','damaged','missing')",
            name="ck_inventory_condition_return",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<InventoryHandover alloc={self.allocation_id} "
            f"item={self.item_name!r} qty={self.quantity}>"
        )
