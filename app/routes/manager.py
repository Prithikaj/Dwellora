"""
dwellora — Accommodation Manager portal blueprint.

All routes require admin or manager role.
Dashboard metrics come from live DB queries.
"""

from flask import Blueprint, render_template

from app.models.employee import Employee
from app.models.allocation import Allocation, AllocationRequest
from app.models.maintenance import MaintenanceRequest
from app.models.building import Bed
from utils.auth import manager_required

manager_bp = Blueprint("manager", __name__, url_prefix="/manager")


@manager_bp.route("/dashboard")
@manager_required
def dashboard():
    """Manager dashboard with live metrics."""
    # Count beds with no active confirmed/checked_in allocation today
    from datetime import date
    from sqlalchemy import and_, not_, exists
    from app.extensions import db
    from app.models.allocation import Allocation as A

    today = date.today()

    # Subquery: bed IDs that are actively occupied today
    occupied_subq = (
        db.session.query(A.bed_id)
        .filter(
            A.status.in_(["confirmed", "checked_in"]),
            A.check_in_date <= today,
            (A.check_out_date == None) | (A.check_out_date >= today),
        )
        .subquery()
    )

    available_beds = (
        Bed.query
        .filter(Bed.status == "available")
        .filter(~Bed.id.in_(db.session.query(occupied_subq.c.bed_id)))
        .count()
    )

    stats = {
        "total_residents":          Employee.query.count(),
        "pending_requests":         AllocationRequest.query.filter_by(status="pending").count(),
        "open_maintenance":         MaintenanceRequest.query.filter_by(status="open").count(),
        "available_beds":           available_beds,
    }

    recent_requests = (
        AllocationRequest.query
        .order_by(AllocationRequest.created_at.desc())
        .limit(5)
        .all()
    )

    return render_template(
        "manager/dashboard.html",
        stats=stats,
        recent_requests=recent_requests,
    )
