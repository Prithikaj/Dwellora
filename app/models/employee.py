"""
dwellora — Employee model.

Extends the User account with HR and contract details.
Every resident user will have exactly one Employee record.
"""

from app.extensions import db
from app.models.mixins import TimestampMixin

GENDER_VALUES = ("male", "female")
SHIFT_VALUES  = ("morning", "afternoon", "night", "rotating")


class Employee(TimestampMixin, db.Model):
    """Employee / resident HR profile."""

    __tablename__ = "employees"

    id              = db.Column(db.Integer, primary_key=True)
    employee_code   = db.Column(db.String(30), nullable=False, unique=True, index=True)
    user_id         = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
        index=True,
    )

    # Personal
    full_name     = db.Column(db.String(150), nullable=False)
    phone         = db.Column(db.String(30),  nullable=True)
    gender        = db.Column(db.String(10),  nullable=False)
    nationality   = db.Column(db.String(80),  nullable=True)

    # Employment
    department    = db.Column(db.String(100), nullable=True)
    designation   = db.Column(db.String(100), nullable=True)
    worksite      = db.Column(db.String(150), nullable=True)
    shift_timing  = db.Column(db.String(20),  nullable=True)

    # Contract & document expiry
    contract_start_date = db.Column(db.Date, nullable=True)
    contract_end_date   = db.Column(db.Date, nullable=True)
    visa_expiry_date    = db.Column(db.Date, nullable=True)
    id_expiry_date      = db.Column(db.Date, nullable=True)

    # ------------------------------------------------------------------ #
    # Relationships                                                        #
    # ------------------------------------------------------------------ #
    user = db.relationship("User", back_populates="employee")

    allocation_requests = db.relationship(
        "AllocationRequest", back_populates="employee", lazy="dynamic"
    )
    allocations = db.relationship(
        "Allocation", back_populates="employee", lazy="dynamic"
    )
    allocation_history = db.relationship(
        "AllocationHistory", back_populates="employee", lazy="dynamic"
    )
    maintenance_requests = db.relationship(
        "MaintenanceRequest", back_populates="employee", lazy="dynamic"
    )
    monthly_charges = db.relationship(
        "MonthlyCharge", back_populates="employee", lazy="dynamic"
    )
    statements = db.relationship(
        "Statement", back_populates="employee", lazy="dynamic"
    )
    documents = db.relationship(
        "Document", back_populates="employee", lazy="dynamic"
    )
    inventory_handovers = db.relationship(
        "InventoryHandover", back_populates="employee", lazy="dynamic"
    )

    # ------------------------------------------------------------------ #
    # DB-level constraints                                                 #
    # ------------------------------------------------------------------ #
    __table_args__ = (
        db.CheckConstraint(
            "gender IN ('male', 'female')",
            name="ck_employees_gender",
        ),
        db.CheckConstraint(
            "shift_timing IS NULL OR shift_timing IN ('morning','afternoon','night','rotating')",
            name="ck_employees_shift",
        ),
        db.CheckConstraint(
            "contract_end_date IS NULL OR contract_end_date >= contract_start_date",
            name="ck_employees_contract_dates",
        ),
    )

    def __repr__(self) -> str:
        return f"<Employee code={self.employee_code!r} name={self.full_name!r}>"
