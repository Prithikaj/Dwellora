"""
dwellora — Authentication decorators and audit helpers.

Provides:
  - admin_required        — only admin role
  - manager_required      — admin or manager role
  - resident_required     — any authenticated active user
  - owner_required        — resident sees only own records (admin/manager bypass)
  - log_audit             — write an AuditLog entry
"""

from functools import wraps
from datetime import datetime, timezone

from flask import abort, request, current_app
from flask_login import current_user, login_required  # noqa: F401 — re-exported


# --------------------------------------------------------------------------- #
# Role decorators                                                              #
# --------------------------------------------------------------------------- #

def admin_required(f):
    """Restrict endpoint to admin role only."""
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not current_user.is_active:
            abort(403)
        if current_user.role != "admin":
            abort(403)
        return f(*args, **kwargs)
    return decorated


def manager_required(f):
    """Restrict endpoint to admin or manager roles."""
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not current_user.is_active:
            abort(403)
        if current_user.role not in ("admin", "manager"):
            abort(403)
        return f(*args, **kwargs)
    return decorated


def resident_required(f):
    """Allow any authenticated, active user."""
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not current_user.is_active:
            abort(403)
        return f(*args, **kwargs)
    return decorated


def owner_required(employee_id_kwarg: str = "employee_id"):
    """
    Decorator factory that enforces record-level access.

    A resident can only access their own records.
    Admin and manager bypass this check.

    Usage:
        @owner_required("employee_id")
        def view_statement(employee_id):
            ...
    """
    def decorator(f):
        @wraps(f)
        @login_required
        def decorated(*args, **kwargs):
            if not current_user.is_active:
                abort(403)
            # Admin and manager can access any record
            if current_user.role in ("admin", "manager"):
                return f(*args, **kwargs)
            # Resident: must own the record
            target_id = kwargs.get(employee_id_kwarg)
            emp = current_user.employee
            if emp is None or emp.id != target_id:
                abort(403)
            return f(*args, **kwargs)
        return decorated
    return decorator


def announce_required(f):
    """Allow Admin, Manager, or any active user explicitly granted can_announce."""
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not current_user.is_active:
            abort(403)
        if current_user.role in ("admin", "manager") or getattr(current_user, "can_announce", False):
            return f(*args, **kwargs)
        abort(403)
    return decorated


def get_assigned_building_ids(user=None):
    """
    Return None if user has organization-wide building access (Admin or unscoped Manager),
    or a List[int] of assigned building IDs if Manager has explicit building assignments.
    """
    u = user or current_user
    if not u or not getattr(u, "is_authenticated", False):
        return []
    if u.role == "admin":
        return None
    if u.role != "manager":
        return []
    from app.models.building import ManagerBuilding
    rows = ManagerBuilding.query.filter_by(user_id=u.id).all()
    if not rows:
        return None
    return [r.building_id for r in rows]


def ensure_building_access(building_id: int, user=None) -> None:
    """Abort 403 if current manager is assigned buildings and building_id is outside them."""
    u = user or current_user
    if not u or not getattr(u, "is_authenticated", False) or not u.is_active:
        abort(403)
    if u.role == "admin":
        return
    if u.role != "manager":
        abort(403)
    assigned = get_assigned_building_ids(u)
    if assigned is not None and int(building_id) not in assigned:
        abort(403)


# --------------------------------------------------------------------------- #
# Audit logging helper                                                         #
# --------------------------------------------------------------------------- #

def log_audit(
    action: str,
    entity_type: str = None,
    entity_id: int = None,
    description: str = None,
    changes: str = None,
) -> None:
    """
    Write an AuditLog row for the current request.

    Safe to call outside a request context — will silently skip.
    """
    try:
        from app.extensions import db
        from app.models.audit import AuditLog

        actor_id = current_user.id if current_user.is_authenticated else None
        ip = request.remote_addr if request else None
        ua = request.user_agent.string[:300] if request else None

        entry = AuditLog(
            user_id=actor_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            ip_address=ip,
            user_agent=ua,
            changes=changes,
            description=description,
            created_at=datetime.now(timezone.utc),
        )
        db.session.add(entry)
        db.session.flush()   # write within caller's transaction
    except Exception as exc:  # noqa: BLE001
        current_app.logger.warning("audit log failed: %s", exc)
