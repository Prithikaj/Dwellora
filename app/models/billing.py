"""
dwellora — Billing models.

Models:
  RentConfiguration  — per-room-type rent rules (overrides Room.monthly_rent)
  MonthlyCharge      — one row per employee per billing period
  Statement          — aggregated statement with payment/deduction details
"""

from datetime import datetime, timezone
from app.extensions import db
from app.models.mixins import TimestampMixin

CHARGE_TYPES          = ("rent", "utility", "penalty", "other")
DEDUCTION_TYPES       = ("advance", "subsidy", "adjustment", "other")
STATEMENT_STATUSES    = ("draft", "issued", "paid", "deducted", "overdue", "cancelled")
CALCULATION_BASIS     = ("per_bed", "per_room_type", "flat_rate")


# =========================================================================== #
# RentConfiguration                                                            #
# =========================================================================== #

class RentConfiguration(TimestampMixin, db.Model):
    """
    Central rent rule table.
    Allows different rates per room type, building or worksite.
    When a monthly charge is calculated, services look here first;
    fallback is Room.monthly_rent.
    """

    __tablename__ = "rent_configurations"

    id               = db.Column(db.Integer, primary_key=True)
    room_type        = db.Column(db.String(20),  nullable=True,  index=True)
    building_id      = db.Column(
        db.Integer,
        db.ForeignKey("buildings.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    worksite         = db.Column(db.String(150),  nullable=True)
    monthly_rate     = db.Column(db.Numeric(10, 2), nullable=False)
    calculation_basis = db.Column(db.String(20),  nullable=False, default="per_bed")
    effective_from   = db.Column(db.Date,          nullable=False)
    effective_to     = db.Column(db.Date,          nullable=True)
    description      = db.Column(db.String(300),  nullable=True)
    is_active        = db.Column(db.Boolean,       nullable=False, default=True)

    building = db.relationship("Building", foreign_keys=[building_id])

    __table_args__ = (
        db.CheckConstraint(
            "monthly_rate >= 0",
            name="ck_rent_config_rate_nonneg",
        ),
        db.CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="ck_rent_config_dates",
        ),
        db.CheckConstraint(
            "calculation_basis IN ('per_bed','per_room_type','flat_rate')",
            name="ck_rent_config_basis",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<RentConfiguration room_type={self.room_type!r} "
            f"rate={self.monthly_rate} from={self.effective_from}>"
        )


# =========================================================================== #
# MonthlyCharge                                                                #
# =========================================================================== #

class MonthlyCharge(TimestampMixin, db.Model):
    """
    One row per employee per billing period.
    Breaks down rent, additional charges and deductions.
    """

    __tablename__ = "monthly_charges"

    id               = db.Column(db.Integer, primary_key=True)
    employee_id      = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    allocation_id    = db.Column(
        db.Integer,
        db.ForeignKey("allocations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    billing_year     = db.Column(db.SmallInteger, nullable=False)
    billing_month    = db.Column(db.SmallInteger, nullable=False)   # 1–12
    billing_period_start = db.Column(db.Date,     nullable=False)
    billing_period_end   = db.Column(db.Date,     nullable=False)

    base_rent          = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    additional_charges = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    deductions         = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    total_amount       = db.Column(db.Numeric(10, 2), nullable=False, default=0)

    charge_type        = db.Column(db.String(20), nullable=False, default="rent")
    deduction_type     = db.Column(db.String(20), nullable=True)
    notes              = db.Column(db.Text,        nullable=True)
    generated_at       = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    # Relationships
    employee   = db.relationship("Employee",   back_populates="monthly_charges")
    allocation = db.relationship("Allocation", foreign_keys=[allocation_id])

    __table_args__ = (
        db.UniqueConstraint(
            "employee_id", "billing_year", "billing_month",
            name="uq_monthly_charge_per_period",
        ),
        db.CheckConstraint(
            "billing_month BETWEEN 1 AND 12",
            name="ck_monthly_charge_month_range",
        ),
        db.CheckConstraint(
            "billing_year >= 2000",
            name="ck_monthly_charge_year_min",
        ),
        db.CheckConstraint(
            "charge_type IN ('rent','utility','penalty','other')",
            name="ck_monthly_charge_type",
        ),
        db.CheckConstraint(
            "deduction_type IS NULL OR "
            "deduction_type IN ('advance','subsidy','adjustment','other')",
            name="ck_monthly_deduction_type",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<MonthlyCharge employee={self.employee_id} "
            f"{self.billing_year}-{self.billing_month:02d} total={self.total_amount}>"
        )


# =========================================================================== #
# Statement                                                                    #
# =========================================================================== #

class Statement(TimestampMixin, db.Model):
    """
    Aggregated monthly statement issued to a resident.
    Summarises all MonthlyCharge rows for the period.
    """

    __tablename__ = "statements"

    id              = db.Column(db.Integer, primary_key=True)
    employee_id     = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    billing_year    = db.Column(db.SmallInteger, nullable=False)
    billing_month   = db.Column(db.SmallInteger, nullable=False)
    period_start    = db.Column(db.Date,          nullable=False)
    period_end      = db.Column(db.Date,          nullable=False)

    total_rent       = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    total_charges    = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    total_deductions = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    net_payable      = db.Column(db.Numeric(10, 2), nullable=False, default=0)

    status          = db.Column(db.String(20), nullable=False, default="draft", index=True)
    generated_at    = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    issued_at       = db.Column(db.DateTime(timezone=True), nullable=True)
    paid_at         = db.Column(db.DateTime(timezone=True), nullable=True)
    notes           = db.Column(db.Text, nullable=True)

    # Relationships
    employee = db.relationship("Employee", back_populates="statements")

    __table_args__ = (
        db.UniqueConstraint(
            "employee_id", "billing_year", "billing_month",
            name="uq_statement_per_period",
        ),
        db.CheckConstraint(
            "billing_month BETWEEN 1 AND 12",
            name="ck_statement_month_range",
        ),
        db.CheckConstraint(
            "status IN ('draft','issued','paid','deducted','overdue','cancelled')",
            name="ck_statement_status",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<Statement employee={self.employee_id} "
            f"{self.billing_year}-{self.billing_month:02d} "
            f"net={self.net_payable} status={self.status!r}>"
        )
