"""
dwellora — Document model.

Stores secure references to employee documents
(passport, visa, ID, contract, etc.).
Actual files are stored on disk under static/uploads/.
"""

from datetime import datetime, timezone
from app.extensions import db
from app.models.mixins import TimestampMixin

DOCUMENT_TYPES = (
    "passport", "visa", "national_id", "contract",
    "medical", "insurance", "other",
)
VERIFICATION_STATUSES = ("pending", "verified", "rejected", "expired")


class Document(TimestampMixin, db.Model):
    """An employee document with a secure file reference."""

    __tablename__ = "documents"

    id                  = db.Column(db.Integer, primary_key=True)
    employee_id         = db.Column(
        db.Integer,
        db.ForeignKey("employees.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    document_type       = db.Column(db.String(30),  nullable=False, index=True)
    document_number     = db.Column(db.String(80),  nullable=True)
    expiry_date         = db.Column(db.Date,         nullable=True, index=True)
    # Relative path inside static/uploads/ — never an absolute path
    file_reference      = db.Column(db.String(300), nullable=True)
    verification_status = db.Column(db.String(20),  nullable=False, default="pending", index=True)
    verified_by_id      = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    verified_at         = db.Column(db.DateTime(timezone=True), nullable=True)
    notes               = db.Column(db.Text, nullable=True)

    # Relationships
    employee    = db.relationship("Employee", back_populates="documents")
    verified_by = db.relationship("User",     foreign_keys=[verified_by_id])

    __table_args__ = (
        db.CheckConstraint(
            "document_type IN ('passport','visa','national_id','contract',"
            "'medical','insurance','other')",
            name="ck_documents_type",
        ),
        db.CheckConstraint(
            "verification_status IN ('pending','verified','rejected','expired')",
            name="ck_documents_verification_status",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<Document employee={self.employee_id} "
            f"type={self.document_type!r} status={self.verification_status!r}>"
        )
