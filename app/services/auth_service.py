"""
dwellora — Authentication service.

All business logic for auth lives here.
Route handlers call these functions — they never touch models directly.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from app.extensions import db
from app.models.user import User

_RESET_SALT = "dwellora-password-reset"
_RESET_MAX_AGE = 3600   # 1 hour


# --------------------------------------------------------------------------- #
# Authentication                                                               #
# --------------------------------------------------------------------------- #

def authenticate_user(email: str, password: str) -> Optional[User]:
    """
    Verify credentials.

    Returns the User if email + password are valid and account is active.
    Returns None for any failure (bad email, bad password, inactive).
    Deliberately indistinguishable error to prevent user enumeration.
    """
    if not email or not password:
        return None
    user = User.query.filter_by(email=email.strip().lower()).first()
    if user is None:
        return None
    if not user.is_active:
        return None
    if not user.check_password(password):
        return None
    return user


def get_user_by_id(user_id: int) -> Optional[User]:
    """Return a User by primary key or None."""
    return db.session.get(User, user_id)


def get_user_by_email(email: str) -> Optional[User]:
    """Return a User by email or None."""
    return User.query.filter_by(email=email.strip().lower()).first()


# --------------------------------------------------------------------------- #
# User management                                                              #
# --------------------------------------------------------------------------- #

def create_user(
    full_name: str,
    email: str,
    password: str,
    role: str = "resident",
) -> User:
    """
    Create and persist a new User.

    Raises ValueError for validation failures.
    Raises IntegrityError (from SQLAlchemy) if email is duplicate.
    """
    email = email.strip().lower()

    if not full_name or len(full_name.strip()) < 2:
        raise ValueError("Full name must be at least 2 characters.")
    if not email or "@" not in email:
        raise ValueError("A valid email address is required.")
    if role not in ("admin", "manager", "resident"):
        raise ValueError(f"Invalid role: {role!r}")

    existing = User.query.filter_by(email=email).first()
    if existing:
        raise ValueError("An account with this email already exists.")

    user = User(full_name=full_name.strip(), email=email, role=role)
    user.set_password(password)   # validates length + hashes

    db.session.add(user)
    db.session.commit()
    return user


def deactivate_user(user_id: int) -> User:
    """Deactivate a user account. Raises ValueError if not found."""
    user = db.session.get(User, user_id)
    if user is None:
        raise ValueError(f"User {user_id} not found.")
    user.is_active = False
    db.session.commit()
    return user


def activate_user(user_id: int) -> User:
    """Reactivate a deactivated user account."""
    user = db.session.get(User, user_id)
    if user is None:
        raise ValueError(f"User {user_id} not found.")
    user.is_active = True
    db.session.commit()
    return user


def change_password(
    user_id: int,
    old_password: str,
    new_password: str,
) -> User:
    """
    Change a user's password after verifying the old one.

    Raises ValueError on failure.
    """
    user = db.session.get(User, user_id)
    if user is None:
        raise ValueError("User not found.")
    if not user.check_password(old_password):
        raise ValueError("Current password is incorrect.")
    user.set_password(new_password)
    db.session.commit()
    return user


# --------------------------------------------------------------------------- #
# Password reset (token-based, demo-friendly)                                  #
# --------------------------------------------------------------------------- #

def _get_serializer() -> URLSafeTimedSerializer:
    secret = current_app.config["SECRET_KEY"]
    return URLSafeTimedSerializer(secret)


def generate_reset_token(email: str) -> Optional[str]:
    """
    Generate a time-limited password-reset token for the given email.

    Returns the token string, or None if no account exists for that email.
    For demo purposes the token is flashed to the user instead of emailed.
    """
    user = get_user_by_email(email)
    if user is None:
        return None
    s = _get_serializer()
    return s.dumps({"user_id": user.id, "email": user.email}, salt=_RESET_SALT)


def verify_reset_token(token: str) -> Optional[User]:
    """
    Validate a password-reset token.

    Returns the User if valid and not expired, otherwise None.
    """
    s = _get_serializer()
    try:
        data = s.loads(token, salt=_RESET_SALT, max_age=_RESET_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None

    user_id = data.get("user_id")
    if not user_id:
        return None
    return db.session.get(User, user_id)


def reset_password_with_token(token: str, new_password: str) -> User:
    """
    Apply a new password after verifying the reset token.

    Raises ValueError if the token is invalid/expired or password too short.
    """
    user = verify_reset_token(token)
    if user is None:
        raise ValueError("This reset link is invalid or has expired.")
    user.set_password(new_password)
    db.session.commit()
    return user
