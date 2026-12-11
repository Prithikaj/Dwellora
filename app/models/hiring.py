"""
dwellora — HiringPlan model.

Used by the occupancy forecasting AI agent to predict
future bed demand from planned headcount additions.
"""

from app.extensions import db
from app.models.mixins import TimestampMixin

PLAN_STATUSES = ("draft", "approved", "active", "completed", "cancelled")


class HiringPlan(TimestampMixin, db.Model):
    """
    A planned hiring batch — feeds the 3-month occupancy forecast.
    """

    __tablename__ = "hiring_plans"

    id                    = db.Column(db.Integer, primary_key=True)
    department            = db.Column(db.String(100), nullable=True,  index=True)
    building_id           = db.Column(
        db.Integer,
        db.ForeignKey("buildings.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    worksite              = db.Column(db.String(150), nullable=True, index=True)
    expected_headcount    = db.Column(db.Integer,    nullable=False)
    expected_joining_date = db.Column(db.Date,        nullable=False, index=True)
    expected_room_type    = db.Column(db.String(20),  nullable=True)
    gender                = db.Column(db.String(10),  nullable=True)
    status                = db.Column(db.String(20),  nullable=False, default="draft", index=True)
    notes                 = db.Column(db.Text,         nullable=True)
    created_by_id         = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Relationships
    building   = db.relationship("Building", foreign_keys=[building_id])
    created_by = db.relationship("User",     foreign_keys=[created_by_id])

    __table_args__ = (
        db.CheckConstraint(
            "expected_headcount >= 1",
            name="ck_hiring_headcount_positive",
        ),
        db.CheckConstraint(
            "status IN ('draft','approved','active','completed','cancelled')",
            name="ck_hiring_status",
        ),
        db.CheckConstraint(
            "gender IS NULL OR gender IN ('male','female','mixed')",
            name="ck_hiring_gender",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<HiringPlan dept={self.department!r} "
            f"headcount={self.expected_headcount} "
            f"joining={self.expected_joining_date}>"
        )
