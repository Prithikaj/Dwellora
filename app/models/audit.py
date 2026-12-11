"""
dwellora — AuditLog model.

Immutable record of every security-relevant and business-critical action.
Never update or delete rows from this table.
"""

from datetime import datetime, timezone
from app.extensions import db

AUDIT_ACTIONS = (
    "login", "logout", "login_failed",
    "create", "update", "delete", "approve", "reject",
    "check_in", "check_out", "transfer",
    "generate_statement", "upload_document", "export",
)


class AuditLog(db.Model):
    """
    Append-only audit log.

    actor_id      — the User who performed the action (NULL = system)
    entity_type   — the model name, e.g. 'Allocation', 'User'
    entity_id     — primary key of the affected record
    action        — what happened
    ip_address    — request IP (for login events)
    changes       — JSON snapshot of before/after values
    """

    __tablename__ = "audit_logs"

    id          = db.Column(db.Integer, primary_key=True)
    user_id     = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    entity_type = db.Column(db.String(50),  nullable=True,  index=True)
    entity_id   = db.Column(db.Integer,     nullable=True,  index=True)
    action      = db.Column(db.String(30),  nullable=False, index=True)
    ip_address  = db.Column(db.String(45),  nullable=True)   # IPv4 or IPv6
    user_agent  = db.Column(db.String(300), nullable=True)
    changes     = db.Column(db.Text,         nullable=True)  # JSON string
    description = db.Column(db.Text,         nullable=True)
    created_at  = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )

    # Relationships
    user = db.relationship("User", back_populates="audit_logs")

    def __repr__(self) -> str:
        return (
            f"<AuditLog user={self.user_id} action={self.action!r} "
            f"entity={self.entity_type}/{self.entity_id}>"
        )
