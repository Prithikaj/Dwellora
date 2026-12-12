"""
dwellora — Admin portal blueprint.

All routes require the admin role.
Dashboard metrics come from live DB queries — never hardcoded.
"""

from flask import Blueprint, render_template, redirect, url_for, flash, request, abort
from flask_login import current_user

from app.extensions import db
from app.models.user import User
from app.models.employee import Employee
from app.models.building import Building
from app.models.allocation import Allocation
from app.models.audit import AuditLog
from app.services.auth_service import create_user, activate_user, deactivate_user
from utils.auth import admin_required, log_audit

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


# --------------------------------------------------------------------------- #
# Dashboard                                                                    #
# --------------------------------------------------------------------------- #

@admin_bp.route("/dashboard")
@admin_required
def dashboard():
    """Admin dashboard — live metrics from the database."""
    stats = {
        "total_users":       User.query.count(),
        "total_employees":   Employee.query.count(),
        "total_buildings":   Building.query.count(),
        "active_allocations": Allocation.query.filter(
            Allocation.status.in_(["confirmed", "checked_in"])
        ).count(),
    }
    recent_audits = (
        AuditLog.query
        .order_by(AuditLog.created_at.desc())
        .limit(10)
        .all()
    )
    recent_users = (
        User.query
        .order_by(User.created_at.desc())
        .limit(5)
        .all()
    )
    return render_template(
        "admin/dashboard.html",
        stats=stats,
        recent_audits=recent_audits,
        recent_users=recent_users,
    )


# --------------------------------------------------------------------------- #
# User management                                                              #
# --------------------------------------------------------------------------- #

@admin_bp.route("/users")
@admin_required
def user_list():
    """Paginated list of all users."""
    page = request.args.get("page", 1, type=int)
    per_page = 20
    pagination = (
        User.query
        .order_by(User.created_at.desc())
        .paginate(page=page, per_page=per_page, error_out=False)
    )
    return render_template("admin/user_list.html", pagination=pagination)


@admin_bp.route("/users/<int:user_id>")
@admin_required
def user_detail(user_id: int):
    """View a single user's details."""
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    return render_template("admin/user_detail.html", user=user)


@admin_bp.route("/users/<int:user_id>/toggle-active", methods=["POST"])
@admin_required
def toggle_user_active(user_id: int):
    """Activate or deactivate a user account."""
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    # Prevent admin from deactivating themselves
    if user.id == current_user.id:
        flash("You cannot deactivate your own account.", "warning")
        return redirect(url_for("admin.user_detail", user_id=user_id))

    try:
        if user.is_active:
            deactivate_user(user_id)
            action_label = "deactivated"
        else:
            activate_user(user_id)
            action_label = "activated"

        log_audit(
            action="update",
            entity_type="User",
            entity_id=user_id,
            description=f"Admin {action_label} user {user.email}",
        )
        flash(f"User {user.full_name} has been {action_label}.", "success")
    except ValueError as e:
        flash(str(e), "error")

    return redirect(url_for("admin.user_detail", user_id=user_id))


@admin_bp.route("/users/create", methods=["GET", "POST"])
@admin_required
def create_user_view():
    """Create a new user account."""
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email     = request.form.get("email", "").strip()
        password  = request.form.get("password", "")
        role      = request.form.get("role", "resident")

        try:
            user = create_user(full_name, email, password, role)
            log_audit(
                action="create",
                entity_type="User",
                entity_id=user.id,
                description=f"Admin created user {user.email} with role {user.role}",
            )
            flash(f"User {user.full_name} created successfully.", "success")
            return redirect(url_for("admin.user_detail", user_id=user.id))
        except ValueError as e:
            flash(str(e), "error")

    return render_template("admin/create_user.html")
