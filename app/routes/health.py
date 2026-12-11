"""
dwellora — Health-check endpoint.

GET /health  →  JSON payload reporting application and database status.
Used by Docker health checks and monitoring tools.
"""

from flask import Blueprint, jsonify, current_app
from sqlalchemy import text
from app.extensions import db

health_bp = Blueprint("health", __name__)


@health_bp.route("/health")
def health():
    """
    Returns the operational status of dwellora.

    Response schema
    ---------------
    {
        "status":   "ok" | "degraded",
        "app":      "dwellora",
        "version":  "1.0.0",
        "database": "connected" | "unreachable",
        "detail":   "<error message if database unreachable>"
    }
    """
    db_status = "connected"
    db_detail = None
    http_status = 200

    try:
        db.session.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        db_status = "unreachable"
        db_detail = str(exc)
        http_status = 503
        current_app.logger.error("Health check — database unreachable: %s", exc)

    overall = "ok" if db_status == "connected" else "degraded"

    payload = {
        "status": overall,
        "app": "dwellora",
        "version": "1.0.0",
        "database": db_status,
    }
    if db_detail:
        payload["detail"] = db_detail

    return jsonify(payload), http_status
