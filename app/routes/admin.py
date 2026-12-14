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
    from app.services.analytics_service import admin_stats
    from datetime import datetime, timezone
    stats        = admin_stats()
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
        now=datetime.now(timezone.utc),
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
    from app.models.building import ManagerBuilding
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    buildings = Building.query.order_by(Building.building_name).all()
    assigned_bids = {
        r.building_id for r in ManagerBuilding.query.filter_by(user_id=user.id).all()
    }
    return render_template(
        "admin/user_detail.html",
        user=user,
        buildings=buildings,
        assigned_bids=assigned_bids,
    )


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


@admin_bp.route("/buildings")
@admin_required
def buildings_page():
    """Admin property management UI (buildings, floors, rooms, beds)."""
    managers = User.query.filter_by(role="manager", is_active=True).order_by(User.full_name).all()
    return render_template("admin/buildings.html", managers=managers)


@admin_bp.route("/users/<int:user_id>/edit", methods=["POST"])
@admin_required
def edit_user_view(user_id: int):
    """Edit user account details (and linked employee profile fields if present)."""
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)

    full_name = (request.form.get("full_name") or "").strip()
    email = (request.form.get("email") or "").strip().lower()
    new_password = request.form.get("new_password") or ""

    if not full_name:
        flash("Full name cannot be empty.", "error")
        return redirect(url_for("admin.user_detail", user_id=user_id))
    if not email or "@" not in email:
        flash("Please enter a valid email address.", "error")
        return redirect(url_for("admin.user_detail", user_id=user_id))

    dup = User.query.filter(User.email == email, User.id != user_id).first()
    if dup is not None:
        flash(f"Email '{email}' is already in use by another account.", "error")
        return redirect(url_for("admin.user_detail", user_id=user_id))

    if new_password and len(new_password) < 8:
        flash("New password must be at least 8 characters.", "error")
        return redirect(url_for("admin.user_detail", user_id=user_id))

    old_email = user.email
    user.full_name = full_name
    user.email = email
    if new_password:
        user.set_password(new_password)

    emp = user.employee
    if emp is not None:
        emp.full_name = full_name
        new_code = (request.form.get("employee_code") or "").strip()
        if new_code and new_code != emp.employee_code:
            dup_code = Employee.query.filter(
                Employee.employee_code == new_code, Employee.id != emp.id
            ).first()
            if dup_code is not None:
                db.session.rollback()
                flash(f"Employee code '{new_code}' is already assigned.", "error")
                return redirect(url_for("admin.user_detail", user_id=user_id))
            emp.employee_code = new_code
        if "department" in request.form:
            emp.department = (request.form.get("department") or "").strip() or None
        if "designation" in request.form:
            emp.designation = (request.form.get("designation") or "").strip() or None
        if "worksite" in request.form:
            emp.worksite = (request.form.get("worksite") or "").strip() or None
        if "phone" in request.form:
            emp.phone = (request.form.get("phone") or "").strip() or None
        new_gender = (request.form.get("gender") or "").strip().lower()
        if new_gender in ("male", "female"):
            emp.gender = new_gender

    db.session.commit()
    log_audit(
        action="update",
        entity_type="User",
        entity_id=user_id,
        description=f"Admin edited user account: {old_email} -> {user.email}",
    )
    flash(f"Updated account details for {user.full_name}.", "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@admin_bp.route("/users/<int:user_id>/permissions", methods=["POST"])
@admin_required
def update_user_permissions(user_id: int):
    """Update granular permissions (can_announce & building assignments)."""
    from app.models.building import ManagerBuilding
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)

    can_announce = bool(request.form.get("can_announce"))
    building_ids = [int(x) for x in request.form.getlist("building_ids") if str(x).isdigit()]

    old_announce = user.can_announce
    user.can_announce = can_announce

    if user.role == "manager":
        ManagerBuilding.query.filter_by(user_id=user.id).delete()
        for bid in building_ids:
            if db.session.get(Building, bid):
                db.session.add(ManagerBuilding(user_id=user.id, building_id=bid))

    db.session.commit()
    log_audit(
        action="update",
        entity_type="User",
        entity_id=user_id,
        description=(
            f"Admin updated permissions for {user.email}: "
            f"can_announce={old_announce}->{can_announce}, buildings={building_ids}"
        ),
    )
    flash(f"Permissions updated for {user.full_name}.", "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@admin_bp.route("/users/<int:user_id>/role", methods=["POST"])
@admin_required
def update_user_role(user_id: int):
    """Change a user's role (admin / manager / resident)."""
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    new_role = (request.form.get("role") or "").strip().lower()
    if new_role not in ("admin", "manager", "resident"):
        flash("Invalid role selected.", "error")
        return redirect(url_for("admin.user_detail", user_id=user_id))
    if user.id == current_user.id and new_role != "admin":
        flash("You cannot remove your own admin role.", "warning")
        return redirect(url_for("admin.user_detail", user_id=user_id))

    old_role = user.role
    if old_role != new_role:
        user.role = new_role
        db.session.commit()
        log_audit(
            action="update",
            entity_type="User",
            entity_id=user_id,
            description=f"Admin changed role for {user.email}: {old_role} -> {new_role}",
        )
        flash(f"Role updated to {new_role.capitalize()} for {user.email}.", "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@admin_bp.route("/users/<int:user_id>/link-employee", methods=["POST"])
@admin_required
def link_employee_profile(user_id: int):
    """Create and link an Employee profile to an existing user account."""
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    if user.employee is not None:
        flash("This user already has a linked employee profile.", "info")
        return redirect(url_for("admin.user_detail", user_id=user_id))

    code = (request.form.get("employee_code") or "").strip()
    gender = (request.form.get("gender") or "male").strip().lower()
    department = (request.form.get("department") or "").strip() or None
    worksite = (request.form.get("worksite") or "").strip() or None
    if not code:
        flash("Employee code is required.", "error")
        return redirect(url_for("admin.user_detail", user_id=user_id))
    if gender not in ("male", "female"):
        flash("Gender must be male or female.", "error")
        return redirect(url_for("admin.user_detail", user_id=user_id))

    from app.services.employee_service import create_employee
    try:
        emp = create_employee({
            "user_id": user.id,
            "employee_code": code,
            "full_name": user.full_name,
            "gender": gender,
            "department": department,
            "worksite": worksite,
        })
        log_audit(
            action="create",
            entity_type="Employee",
            entity_id=emp["id"],
            description=f"Admin linked employee {code} to user {user.email}",
        )
        flash(f"Employee profile {code} linked to {user.full_name}.", "success")
    except ValueError as e:
        flash(str(e), "error")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@admin_bp.route("/users/create", methods=["GET", "POST"])
@admin_required
def create_user_view():
    """Create a new user account (and optionally an Employee profile)."""
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email     = request.form.get("email", "").strip()
        password  = request.form.get("password", "")
        role      = request.form.get("role", "resident")
        emp_code  = (request.form.get("employee_code") or "").strip()
        gender    = (request.form.get("gender") or "male").strip().lower()
        department = (request.form.get("department") or "").strip() or None
        worksite   = (request.form.get("worksite") or "").strip() or None
        phone      = (request.form.get("phone") or "").strip() or None

        try:
            user = create_user(full_name, email, password, role)
            if emp_code:
                from app.services.employee_service import create_employee
                create_employee({
                    "user_id": user.id,
                    "employee_code": emp_code,
                    "full_name": user.full_name,
                    "phone": phone,
                    "gender": gender if gender in ("male", "female") else "male",
                    "department": department,
                    "worksite": worksite,
                })
            log_audit(
                action="create",
                entity_type="User",
                entity_id=user.id,
                description=f"Admin created user {user.email} with role {user.role}",
            )
            flash(f"User {user.full_name} ({user.role}) created successfully.", "success")
            return redirect(url_for("admin.user_detail", user_id=user.id))
        except ValueError as e:
            flash(str(e), "error")

    return render_template("admin/create_user.html")
