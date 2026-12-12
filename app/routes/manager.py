"""
dwellora — Accommodation Manager portal blueprint.

All routes require admin or manager role.
Dashboard metrics come from live DB queries.
"""

from flask import Blueprint, render_template

from app.models.allocation import AllocationRequest
from utils.auth import manager_required

manager_bp = Blueprint("manager", __name__, url_prefix="/manager")


@manager_bp.route("/dashboard")
@manager_required
def dashboard():
    """Manager dashboard with live metrics."""
    from app.services.analytics_service import manager_stats
    from app.models.allocation import AllocationRequest

    stats = manager_stats()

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
