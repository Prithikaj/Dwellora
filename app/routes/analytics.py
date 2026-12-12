"""
dwellora — Analytics and AI routes (Phases 13 & 14).

Dashboards:
  GET /api/analytics/admin     admin stats JSON
  GET /api/analytics/manager   manager stats JSON
  GET /api/analytics/resident  resident stats JSON (own only)

Charts (all JSON, consumed by Chart.js):
  GET /api/analytics/charts/occupancy-by-building
  GET /api/analytics/charts/monthly-trends
  GET /api/analytics/charts/maintenance-categories
  GET /api/analytics/charts/monthly-charges
  GET /api/analytics/charts/occupancy-projection

AI:
  POST /api/ai/recommend-bed   bed recommendation engine
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, render_template, request, abort
from flask_login import current_user

from app.services import analytics_service as asvc
from app.services import recommendation_service as rsvc
from app.services import nl_search_service as nlsvc
from app.services import forecast_service as fsvc
from utils.auth import admin_required, manager_required, resident_required

analytics_bp = Blueprint("analytics", __name__)


def _ok(data, status: int = 200):
    return jsonify(data), status


def _err(msg: str, status: int = 400):
    return jsonify({"error": msg}), status


# --------------------------------------------------------------------------- #
# Dashboard data APIs                                                          #
# --------------------------------------------------------------------------- #

@analytics_bp.get("/api/analytics/admin")
@admin_required
def api_admin_stats():
    return _ok(asvc.admin_stats())


@analytics_bp.get("/api/analytics/manager")
@manager_required
def api_manager_stats():
    return _ok(asvc.manager_stats())


@analytics_bp.get("/api/analytics/resident")
@resident_required
def api_resident_stats():
    emp = current_user.employee
    if emp is None:
        return _ok({})
    return _ok(asvc.resident_stats(emp.id))


# --------------------------------------------------------------------------- #
# Chart data APIs                                                              #
# --------------------------------------------------------------------------- #

@analytics_bp.get("/api/analytics/charts/occupancy-by-building")
@manager_required
def chart_occupancy_by_building():
    return _ok(asvc.chart_occupancy_by_building())


@analytics_bp.get("/api/analytics/charts/monthly-trends")
@manager_required
def chart_monthly_trends():
    months = request.args.get("months", 6, type=int)
    return _ok(asvc.chart_monthly_trends(months=months))


@analytics_bp.get("/api/analytics/charts/maintenance-categories")
@manager_required
def chart_maintenance_categories():
    return _ok(asvc.chart_maintenance_by_category())


@analytics_bp.get("/api/analytics/charts/monthly-charges")
@manager_required
def chart_monthly_charges():
    months = request.args.get("months", 6, type=int)
    return _ok(asvc.chart_monthly_charges(months=months))


@analytics_bp.get("/api/analytics/charts/occupancy-projection")
@manager_required
def chart_occupancy_projection():
    months = request.args.get("months", 3, type=int)
    return _ok(asvc.chart_occupancy_projection(months=months))


# --------------------------------------------------------------------------- #
# AI bed recommendation (Phase 14)                                            #
# --------------------------------------------------------------------------- #

@analytics_bp.post("/api/ai/recommend-bed")
@resident_required
def api_recommend_bed():
    """
    POST /api/ai/recommend-bed

    Body:
      employee_id         int   (managers: any; residents: own only)
      check_in            date  YYYY-MM-DD (required)
      check_out           date  optional
      preferred_building_id int optional
      preferred_room_type str  optional
      max_budget          float optional
      required_amenities  [str] optional
      top_n               int   optional (default 5)
      enhance_with_ai     bool  optional (default false)
    """
    body = request.get_json(silent=True) or {}

    # Residents may only get recommendations for themselves
    role = current_user.role
    if role == "resident":
        emp = current_user.employee
        if emp is None:
            return _err("No employee record linked to your account.", 400)
        employee_id = emp.id
    else:
        employee_id = body.get("employee_id")
        if not employee_id:
            emp = current_user.employee
            employee_id = emp.id if emp else None
        if not employee_id:
            return _err("employee_id is required.", 400)

    ci_raw = body.get("check_in")
    if not ci_raw:
        return _err("check_in date is required.", 400)
    try:
        check_in = date.fromisoformat(ci_raw)
    except ValueError:
        return _err("Invalid check_in date.", 400)

    co_raw = body.get("check_out")
    check_out = None
    if co_raw:
        try:
            check_out = date.fromisoformat(co_raw)
        except ValueError:
            return _err("Invalid check_out date.", 400)

    max_budget = None
    if body.get("max_budget") is not None:
        try:
            max_budget = Decimal(str(body["max_budget"]))
        except (InvalidOperation, ValueError):
            return _err("max_budget must be a number.", 400)

    amenities = body.get("required_amenities")
    if amenities and isinstance(amenities, str):
        amenities = [a.strip() for a in amenities.split(",") if a.strip()]

    try:
        result = rsvc.recommend_beds(
            employee_id=int(employee_id),
            check_in=check_in,
            check_out=check_out,
            preferred_building_id=body.get("preferred_building_id"),
            preferred_room_type=body.get("preferred_room_type"),
            max_budget=max_budget,
            required_amenities=amenities,
            top_n=int(body.get("top_n", 5)),
        )

        # Optionally enhance top recommendation with Groq
        if body.get("enhance_with_ai") and result["recommendations"]:
            from app.extensions import db
            from app.models.employee import Employee
            emp_obj = db.session.get(Employee, int(employee_id))
            if emp_obj:
                top = result["recommendations"][0]
                top["explanation"] = rsvc.enhance_explanation_with_ai(top, emp_obj)

        return _ok(result)
    except ValueError as e:
        return _err(str(e), 400)


# --------------------------------------------------------------------------- #
# Phase 15 — Natural-language search                                         #
# --------------------------------------------------------------------------- #

@analytics_bp.post("/api/ai/search")
@manager_required
def api_nl_search():
    """
    POST /api/ai/search
    Body: { query: "...", page?: int, per_page?: int }
    """
    body     = request.get_json(silent=True) or {}
    query    = (body.get("query") or "").strip()
    page     = max(1, int(body.get("page",     1)))
    per_page = max(1, min(100, int(body.get("per_page", 20))))

    if not query:
        return _err("query is required.", 400)

    result = nlsvc.natural_language_search(query, page=page, per_page=per_page)
    return _ok(result)


@analytics_bp.get("/manager/search")
@manager_required
def nl_search_page():
    return render_template("manager/nl_search.html")


# --------------------------------------------------------------------------- #
# Phase 16 — Occupancy forecast                                              #
# --------------------------------------------------------------------------- #

@analytics_bp.get("/api/ai/occupancy-forecast")
@manager_required
def api_occupancy_forecast():
    """
    GET /api/ai/occupancy-forecast
    Query params: months (default 3), building_id (optional)
    """
    months      = request.args.get("months",      3,    type=int)
    building_id = request.args.get("building_id", None, type=int)
    months = max(1, min(6, months))
    result = fsvc.occupancy_forecast(months=months, building_id=building_id)
    return _ok(result)


@analytics_bp.get("/manager/forecast")
@manager_required
def forecast_page():
    return render_template("manager/forecast.html")


# --------------------------------------------------------------------------- #
# HTML dashboard pages                                                         #
# --------------------------------------------------------------------------- #

@analytics_bp.get("/admin/analytics")
@admin_required
def admin_analytics_page():
    return render_template("admin/analytics.html")


@analytics_bp.get("/manager/analytics")
@manager_required
def manager_analytics_page():
    return render_template("manager/analytics.html")
