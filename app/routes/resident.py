"""
dwellora — Resident portal blueprint.

All routes require an authenticated, active user.
Residents can only see their own records — enforced here, not just in templates.
"""

from datetime import date
from flask import Blueprint, render_template, abort
from flask_login import current_user

from app.models.allocation import Allocation
from app.models.notification import Notification
from utils.auth import resident_required

resident_bp = Blueprint("resident", __name__, url_prefix="/resident")


@resident_bp.route("/dashboard")
@resident_required
def dashboard():
    """Resident dashboard — shows own allocation, notifications, and quick links."""
    employee = current_user.employee

    current_allocation = None
    if employee:
        today = date.today()
        current_allocation = (
            Allocation.query
            .filter_by(employee_id=employee.id)
            .filter(Allocation.status.in_(["confirmed", "checked_in"]))
            .filter(Allocation.check_in_date <= today)
            .filter(
                (Allocation.check_out_date == None) |
                (Allocation.check_out_date >= today)
            )
            .order_by(Allocation.check_in_date.desc())
            .first()
        )

    unread_notifications = []
    if current_user.id:
        unread_notifications = (
            Notification.query
            .filter_by(user_id=current_user.id, is_read=False)
            .order_by(Notification.created_at.desc())
            .limit(5)
            .all()
        )

    return render_template(
        "resident/dashboard.html",
        employee=employee,
        current_allocation=current_allocation,
        unread_notifications=unread_notifications,
    )
