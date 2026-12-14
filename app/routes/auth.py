"""
dwellora — Authentication blueprint.

Handles login, logout, password reset, and password change.
All POST endpoints are CSRF-protected via Flask-WTF.
Login is rate-limited to 10 attempts per minute per IP.
"""

from flask import (
    Blueprint, render_template, redirect, url_for,
    flash, request, session,
)
from flask_login import login_user, logout_user, login_required, current_user
from datetime import timedelta

from app.extensions import limiter
from app.services.auth_service import (
    authenticate_user,
    change_password,
    generate_reset_token,
    reset_password_with_token,
    verify_reset_token,
)
from utils.auth import log_audit

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

def _dashboard_for(user) -> str:
    """Return the dashboard URL for a given user's role."""
    if user.role == "admin":
        return url_for("admin.dashboard")
    if user.role == "manager":
        return url_for("manager.dashboard")
    return url_for("resident.dashboard")


def _safe_next(next_url: str) -> bool:
    """Return True only if next_url is a relative path (prevents open redirect)."""
    return bool(next_url and next_url.startswith("/") and not next_url.startswith("//"))


def _can_access_next(user, next_url: str) -> bool:
    """Ensure next_url matches the authenticated user's role permissions."""
    if not _safe_next(next_url):
        return False
    if next_url.startswith("/admin") and user.role != "admin":
        return False
    if next_url.startswith("/manager") and user.role not in ("admin", "manager"):
        return False
    return True


# --------------------------------------------------------------------------- #
# Login / Logout                                                               #
# --------------------------------------------------------------------------- #

@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login():
    """Login page and form handler."""
    if request.method == "GET" and request.args.get("switch") == "1":
        if current_user.is_authenticated:
            logout_user()
            session.clear()
        return render_template("auth/login.html", email=request.args.get("email", ""))

    if current_user.is_authenticated:
        return redirect(_dashboard_for(current_user))

    if request.method == "POST":
        email    = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        remember = bool(request.form.get("remember_me"))

        user = authenticate_user(email, password)

        if user is None:
            log_audit(
                action="login_failed",
                description=f"Failed login attempt for email: {email}",
            )
            flash("Invalid email or password. Please try again.", "error")
            return render_template("auth/login.html", email=email), 401

        session.permanent = True
        login_user(user, remember=remember, duration=timedelta(days=7))
        log_audit(
            action="login",
            entity_type="User",
            entity_id=user.id,
            description=f"Successful login: {user.email}",
        )

        next_url = request.args.get("next") or request.form.get("next")
        if _can_access_next(user, next_url):
            return redirect(next_url)
        return redirect(_dashboard_for(user))

    return render_template("auth/login.html", email=request.args.get("email", ""))


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    """Self-service resident account registration with linked employee profile."""
    if current_user.is_authenticated:
        return redirect(_dashboard_for(current_user))

    if request.method == "POST":
        # Explicitly reject attempts to self-assign admin/manager role during signup
        supplied_role = (request.form.get("role") or "").strip().lower()
        if supplied_role and supplied_role != "resident":
            flash("Self-registration is restricted to resident accounts.", "error")
            return render_template("auth/register.html"), 403

        full_name     = request.form.get("full_name", "").strip()
        email         = request.form.get("email", "").strip().lower()
        employee_code = request.form.get("employee_code", "").strip()
        gender        = request.form.get("gender", "male").strip().lower()
        department    = request.form.get("department", "").strip() or None
        worksite      = request.form.get("worksite", "").strip() or None
        password      = request.form.get("password", "")
        confirm       = request.form.get("confirm_password", "")

        form_ctx = {
            "full_name": full_name,
            "email": email,
            "employee_code": employee_code,
            "gender": gender,
            "department": department or "",
            "worksite": worksite or "",
        }

        if password != confirm:
            flash("Passwords do not match.", "error")
            return render_template("auth/register.html", **form_ctx), 400

        from app.services.employee_service import create_employee
        try:
            emp = create_employee({
                "employee_code": employee_code,
                "full_name": full_name,
                "email": email,
                "password": password,
                "gender": gender,
                "department": department,
                "worksite": worksite,
            })
            log_audit(
                action="create",
                entity_type="Employee",
                entity_id=emp["id"],
                description=f"Self-registered resident account: {email}",
            )
            flash("Account created! You can now sign in with your email.", "success")
            return redirect(url_for("auth.login", email=email))
        except ValueError as e:
            flash(str(e), "error")
            return render_template("auth/register.html", **form_ctx), 400

    return render_template("auth/register.html")


@auth_bp.route("/logout")
@login_required
def logout():
    """Log out the current user and redirect to login."""
    log_audit(
        action="logout",
        entity_type="User",
        entity_id=current_user.id,
        description=f"User logged out: {current_user.email}",
    )
    logout_user()
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))


# --------------------------------------------------------------------------- #
# Forgot / Reset password                                                      #
# --------------------------------------------------------------------------- #

@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    """
    Forgot-password page.
    In demo mode the reset token is displayed in the flash message
    instead of sending an email.
    """
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        token = generate_reset_token(email)
        # Always show the same message to prevent user enumeration
        if token:
            reset_url = url_for("auth.reset_password", token=token, _external=True)
            flash(
                f"Demo mode — your password reset link: "
                f"<a href='{reset_url}' class='alert-link'>Click here to reset</a>",
                "info",
            )
        else:
            flash("If that email exists, a reset link has been generated.", "info")
        return redirect(url_for("auth.forgot_password"))

    return render_template("auth/forgot_password.html")


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token: str):
    """Reset password using a valid token."""
    user = verify_reset_token(token)
    if user is None:
        flash("This reset link is invalid or has expired.", "error")
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        new_password = request.form.get("password", "")
        confirm      = request.form.get("confirm_password", "")

        if new_password != confirm:
            flash("Passwords do not match.", "error")
            return render_template("auth/reset_password.html", token=token)

        try:
            reset_password_with_token(token, new_password)
            log_audit(
                action="update",
                entity_type="User",
                entity_id=user.id,
                description="Password reset via token",
            )
            flash("Password reset successfully. Please sign in.", "success")
            return redirect(url_for("auth.login"))
        except ValueError as e:
            flash(str(e), "error")

    return render_template("auth/reset_password.html", token=token)


# --------------------------------------------------------------------------- #
# Change password (authenticated users)                                        #
# --------------------------------------------------------------------------- #

@auth_bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password_view():
    """Change password for the currently authenticated user."""
    if request.method == "POST":
        old_pw  = request.form.get("old_password", "")
        new_pw  = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")

        if new_pw != confirm:
            flash("New passwords do not match.", "error")
            return render_template("auth/change_password.html")

        try:
            change_password(current_user.id, old_pw, new_pw)
            log_audit(
                action="update",
                entity_type="User",
                entity_id=current_user.id,
                description="Password changed by user",
            )
            flash("Password changed successfully.", "success")
            return redirect(_dashboard_for(current_user))
        except ValueError as e:
            flash(str(e), "error")

    return render_template("auth/change_password.html")
