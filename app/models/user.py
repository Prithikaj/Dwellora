"""
dwellora — User model.

Handles authentication for all three roles:
  admin | manager | resident
"""

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError
from flask_login import UserMixin

from app.extensions import db
from app.models.mixins import TimestampMixin

_ph = PasswordHasher()

ROLES = ("admin", "manager", "resident")


class User(UserMixin, TimestampMixin, db.Model):
    """Platform user — one row per login account."""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(254), nullable=False, unique=True, index=True)
    password_hash = db.Column(db.String(512), nullable=False)
    role = db.Column(
        db.String(20),
        nullable=False,
        default="resident",
    )
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    can_announce = db.Column(db.Boolean, nullable=False, default=False)

    # ------------------------------------------------------------------ #
    # Relationships                                                        #
    # ------------------------------------------------------------------ #
    # one-to-one back-ref from Employee
    employee = db.relationship(
        "Employee", back_populates="user", uselist=False, lazy="select"
    )
    audit_logs = db.relationship(
        "AuditLog", back_populates="user", lazy="dynamic"
    )
    notifications = db.relationship(
        "Notification", back_populates="user", lazy="dynamic"
    )
    building_assignments = db.relationship(
        "ManagerBuilding", back_populates="user", lazy="dynamic",
        cascade="all, delete-orphan",
    )

    # ------------------------------------------------------------------ #
    # DB-level constraints                                                 #
    # ------------------------------------------------------------------ #
    __table_args__ = (
        db.CheckConstraint(
            "role IN ('admin', 'manager', 'resident')",
            name="ck_users_role",
        ),
        db.CheckConstraint(
            "length(email) >= 5",
            name="ck_users_email_length",
        ),
    )

    # ------------------------------------------------------------------ #
    # Password helpers                                                     #
    # ------------------------------------------------------------------ #
    def set_password(self, plaintext: str) -> None:
        """Hash and store a password using Argon2id."""
        if not plaintext or len(plaintext) < 8:
            raise ValueError("Password must be at least 8 characters.")
        self.password_hash = _ph.hash(plaintext)

    def check_password(self, plaintext: str) -> bool:
        """Return True if plaintext matches the stored hash."""
        try:
            return _ph.verify(self.password_hash, plaintext)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    # ------------------------------------------------------------------ #
    # Flask-Login interface                                                #
    # ------------------------------------------------------------------ #
    def get_id(self) -> str:
        return str(self.id)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def is_manager(self) -> bool:
        return self.role == "manager"

    @property
    def is_resident(self) -> bool:
        return self.role == "resident"

    def __repr__(self) -> str:
        return f"<User id={self.id} email={self.email!r} role={self.role!r}>"
