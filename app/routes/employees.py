"""
dwellora — Employee management routes (Phase 6).

HTML pages  (manager portal):
  GET  /employees                 — directory
  GET  /employees/<id>            — profile detail
  GET  /employees/<id>/history    — accommodation history

API  (JSON, prefix /api/employees):
  GET    /api/employees                     list + search + filter + sort
  POST   /api/employees                     create (admin)
  GET    /api/employees/<id>                get one (admin/manager full; resident own only)
  PATCH  /api/employees/<id>                update (admin)
  POST   /api/employees/<id>/deactivate     deactivate (admin)
  POST   /api/employees/<id>/reactivate     reactivate (admin)
  GET    /api/employees/<id>/history        accommodation history
  GET    /api/employees/<id>/allocation     current active allocation
  GET    /api/employees/expiring/contracts  contracts expiring ≤ 30 days (manager)
  GET    /api/employees/expiring/visas      visas expiring ≤ 60 days (manager)
  GET    /api/employees/meta/departments    distinct dept list
  GET    /api/employees/meta/nationalities  distinct nationality list
  GET    /api/employees/meta/worksites      distinct worksite list

Resident self-service:
  GET  /resident/profile           — view own profile
  GET  /resident/profile/history   — own accommodation history
"""

from __future__ import annotations

from flask import (
    Blueprint, jsonify, render_template, request,
    redirect, url_for, flash, abort,
)
from flask_login import current_user
from pydantic import ValidationError

from app.services import employee_service as svc
from utils.auth import admin_required, manager_required, resident_required, log_audit

employees_bp = Blueprint("employees", __name__)


# --------------------------------------------------------------------------- #
# Shared helpers                                                               #
# --------------------------------------------------------------------------- #

def _ok(data, status: int = 200):
    return jsonify(data), status


def _err(message: str, status: int = 400):
    return jsonify({"error": message}), status


def _parse_body(schema_class):
    body = request.get_json(silent=True) or {}
    try:
        parsed = schema_class(**body)
        return parsed.model_dump(exclude_none=False), None
    except ValidationError as exc:
        messages = [
            f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"
            for e in exc.errors()
        ]
        return None, _err("; ".join(messages), 422)


def _pagination_args():
    page     = max(1, request.args.get("page",     1,  type=int))
    per_page = max(1, min(100, request.args.get("per_page", 20, type=int)))
    return page, per_page


def _sort_args():
    sort_by  = request.args.get("sort_by",  "full_name")
    sort_dir = request.args.get("sort_dir", "asc")
    if sort_dir not in ("asc", "desc"):
        sort_dir = "asc"
    return sort_by, sort_dir


# =========================================================================== #
# HTML — Manager employee directory                                            #
# =========================================================================== #

@employees_bp.get("/employees")
@manager_required
def employee_list():
    """Paginated, searchable employee directory for managers."""
    page, per_page = _pagination_args()
    search     = request.args.get("search", "").strip()
    department = request.args.get("department", "").strip()
    nationality = request.args.get("nationality", "").strip()
    gender     = request.args.get("gender", "").strip()
    contract   = request.args.get("contract_status", "").strip()
    worksite   = request.args.get("worksite", "").strip()
    sort_by, sort_dir = _sort_args()

    is_admin = current_user.role == "admin"

    employees, meta = svc.list_employees(
        page=page,
        per_page=per_page,
        search=search or None,
        department=department or None,
        nationality=nationality or None,
        gender=gender or None,
        contract_status=contract or None,
        worksite=worksite or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
        include_sensitive=is_admin,
    )

    departments   = svc.distinct_departments()
    nationalities = svc.distinct_nationalities()
    worksites     = svc.distinct_worksites()

    return render_template(
        "manager/employee_list.html",
        employees=employees,
        meta=meta,
        filters={
            "search": search, "department": department,
            "nationality": nationality, "gender": gender,
            "contract_status": contract, "worksite": worksite,
            "sort_by": sort_by, "sort_dir": sort_dir,
        },
        departments=departments,
        nationalities=nationalities,
        worksites=worksites,
    )


@employees_bp.get("/employees/<int:employee_id>")
@manager_required
def employee_detail(employee_id: int):
    """Employee profile detail page."""
    is_admin = current_user.role == "admin"
    try:
        employee = svc.get_employee(employee_id, include_sensitive=is_admin)
    except ValueError:
        abort(404)

    from app.services import allocation_service as asvc

    active_alloc = svc.get_active_allocation(employee_id)
    history, _   = svc.get_accommodation_history(employee_id, page=1, per_page=100)
    booking_requests, _ = asvc.list_requests(employee_id=employee_id, page=1, per_page=100)

    return render_template(
        "manager/employee_detail.html",
        employee=employee,
        active_alloc=active_alloc,
        recent_history=history,
        booking_requests=booking_requests,
        is_admin=is_admin,
    )


@employees_bp.get("/employees/<int:employee_id>/history")
@manager_required
def employee_history(employee_id: int):
    """Full accommodation history for an employee."""
    page, per_page = _pagination_args()
    try:
        employee = svc.get_employee(employee_id)
    except ValueError:
        abort(404)
    history, meta = svc.get_accommodation_history(employee_id, page=page, per_page=per_page)
    return render_template(
        "manager/employee_history.html",
        employee=employee,
        history=history,
        meta=meta,
    )


# =========================================================================== #
# HTML — Resident self-service                                                 #
# =========================================================================== #

@employees_bp.get("/resident/profile")
@resident_required
def resident_profile():
    """Resident views their own profile, all bookings, rooms, dates, and requests."""
    from app.services import allocation_service as asvc

    employee = svc.get_employee_by_user_id(current_user.id, include_sensitive=True)
    if employee is None:
        return render_template(
            "resident/profile.html",
            employee=None,
            active_alloc=None,
            all_bookings=[],
            booking_requests=[],
        )
    active_alloc = svc.get_active_allocation(employee["id"])
    all_bookings, _ = svc.get_accommodation_history(employee["id"], page=1, per_page=100)
    booking_requests, _ = asvc.list_requests(employee_id=employee["id"], page=1, per_page=100)
    return render_template(
        "resident/profile.html",
        employee=employee,
        active_alloc=active_alloc,
        all_bookings=all_bookings,
        booking_requests=booking_requests,
    )


@employees_bp.get("/resident/profile/history")
@resident_required
def resident_accommodation_history():
    """Resident views their own accommodation history."""
    page, per_page = _pagination_args()
    employee = svc.get_employee_by_user_id(current_user.id)
    if employee is None:
        return render_template("resident/accommodation_history.html",
                               employee=None, history=[], meta={})
    history, meta = svc.get_accommodation_history(employee["id"], page=page, per_page=per_page)
    return render_template(
        "resident/accommodation_history.html",
        employee=employee,
        history=history,
        meta=meta,
    )


# =========================================================================== #
# API — List employees                                                         #
# =========================================================================== #

@employees_bp.get("/api/employees")
@manager_required
def api_list_employees():
    """
    GET /api/employees

    Query params: page, per_page, search, department, nationality,
                  gender, contract_status, worksite, sort_by, sort_dir,
                  is_active
    """
    page, per_page = _pagination_args()
    sort_by, sort_dir = _sort_args()
    is_admin = current_user.role == "admin"

    is_active_raw = request.args.get("is_active")
    is_active = None
    if is_active_raw is not None:
        is_active = is_active_raw.lower() in ("true", "1", "yes")

    employees, meta = svc.list_employees(
        page=page,
        per_page=per_page,
        search=request.args.get("search"),
        department=request.args.get("department"),
        nationality=request.args.get("nationality"),
        gender=request.args.get("gender"),
        contract_status=request.args.get("contract_status"),
        worksite=request.args.get("worksite"),
        sort_by=sort_by,
        sort_dir=sort_dir,
        include_sensitive=is_admin,
        is_active=is_active,
    )
    return _ok({"employees": employees, "meta": meta})


# =========================================================================== #
# API — Create                                                                 #
# =========================================================================== #

@employees_bp.post("/api/employees")
@admin_required
def api_create_employee():
    """POST /api/employees"""
    from app.schemas.employee import EmployeeCreate
    data, err = _parse_body(EmployeeCreate)
    if err:
        return err
    try:
        employee = svc.create_employee(data)
        log_audit(
            action="create",
            entity_type="Employee",
            entity_id=employee["id"],
            description=f"Admin created employee {employee['employee_code']} — {employee['full_name']}",
        )
        return _ok(employee, 201)
    except ValueError as e:
        return _err(str(e), 409 if "already" in str(e).lower() else 400)


# =========================================================================== #
# API — Get one                                                                #
# =========================================================================== #

@employees_bp.get("/api/employees/<int:employee_id>")
@resident_required
def api_get_employee(employee_id: int):
    """
    GET /api/employees/<id>

    Admin/manager: full record (with sensitive fields).
    Resident: own record only.
    """
    role = current_user.role
    if role == "resident":
        # Residents may only view their own record
        own = svc.get_employee_by_user_id(current_user.id, include_sensitive=True)
        if own is None or own["id"] != employee_id:
            abort(403)
        return _ok(own)

    include_sensitive = (role == "admin")
    try:
        return _ok(svc.get_employee(employee_id, include_sensitive=include_sensitive))
    except ValueError as e:
        return _err(str(e), 404)


# =========================================================================== #
# API — Update                                                                 #
# =========================================================================== #

@employees_bp.patch("/api/employees/<int:employee_id>")
@admin_required
def api_update_employee(employee_id: int):
    """PATCH /api/employees/<id>"""
    from app.schemas.employee import EmployeeUpdate
    data, err = _parse_body(EmployeeUpdate)
    if err:
        return err
    data = {k: v for k, v in data.items() if v is not None}
    try:
        employee = svc.update_employee(employee_id, data)
        log_audit(
            action="update",
            entity_type="Employee",
            entity_id=employee_id,
            description=f"Admin updated employee {employee_id}",
        )
        return _ok(employee)
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 409)


# =========================================================================== #
# API — Deactivate / Reactivate                                                #
# =========================================================================== #

@employees_bp.post("/api/employees/<int:employee_id>/deactivate")
@admin_required
def api_deactivate_employee(employee_id: int):
    """POST /api/employees/<id>/deactivate"""
    try:
        employee = svc.deactivate_employee(employee_id)
        log_audit(
            action="update",
            entity_type="Employee",
            entity_id=employee_id,
            description=f"Admin deactivated employee {employee_id}",
        )
        return _ok(employee)
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 409)


@employees_bp.post("/api/employees/<int:employee_id>/reactivate")
@admin_required
def api_reactivate_employee(employee_id: int):
    """POST /api/employees/<id>/reactivate"""
    try:
        employee = svc.reactivate_employee(employee_id)
        log_audit(
            action="update",
            entity_type="Employee",
            entity_id=employee_id,
            description=f"Admin reactivated employee {employee_id}",
        )
        return _ok(employee)
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 409)


# =========================================================================== #
# API — Accommodation history + active allocation                              #
# =========================================================================== #

@employees_bp.get("/api/employees/<int:employee_id>/history")
@resident_required
def api_accommodation_history(employee_id: int):
    """
    GET /api/employees/<id>/history

    Residents can only access their own history.
    """
    if current_user.role == "resident":
        own = svc.get_employee_by_user_id(current_user.id)
        if own is None or own["id"] != employee_id:
            abort(403)

    page, per_page = _pagination_args()
    try:
        history, meta = svc.get_accommodation_history(employee_id, page=page, per_page=per_page)
        return _ok({"history": history, "meta": meta})
    except ValueError as e:
        return _err(str(e), 404)


@employees_bp.get("/api/employees/<int:employee_id>/allocation")
@resident_required
def api_active_allocation(employee_id: int):
    """
    GET /api/employees/<id>/allocation

    Returns the current active allocation or null.
    Residents can only access their own.
    """
    if current_user.role == "resident":
        own = svc.get_employee_by_user_id(current_user.id)
        if own is None or own["id"] != employee_id:
            abort(403)
    try:
        svc.get_employee(employee_id)   # 404 guard
    except ValueError as e:
        return _err(str(e), 404)
    alloc = svc.get_active_allocation(employee_id)
    return _ok({"allocation": alloc})


# =========================================================================== #
# API — Expiring contracts / visas                                             #
# =========================================================================== #

@employees_bp.get("/api/employees/expiring/contracts")
@manager_required
def api_expiring_contracts():
    """GET /api/employees/expiring/contracts?days=30"""
    days = request.args.get("days", 30, type=int)
    return _ok({"employees": svc.expiring_contracts(days_ahead=days)})


@employees_bp.get("/api/employees/expiring/visas")
@manager_required
def api_expiring_visas():
    """GET /api/employees/expiring/visas?days=60"""
    days = request.args.get("days", 60, type=int)
    return _ok({"employees": svc.expiring_visas(days_ahead=days)})


# =========================================================================== #
# API — Metadata dropdowns                                                     #
# =========================================================================== #

@employees_bp.get("/api/employees/meta/departments")
@manager_required
def api_departments():
    return _ok({"departments": svc.distinct_departments()})


@employees_bp.get("/api/employees/meta/nationalities")
@manager_required
def api_nationalities():
    return _ok({"nationalities": svc.distinct_nationalities()})


@employees_bp.get("/api/employees/meta/worksites")
@manager_required
def api_worksites():
    return _ok({"worksites": svc.distinct_worksites()})


@employees_bp.get("/api/employees/unallocated")
@manager_required
def api_unallocated_employees():
    """
    GET /api/employees/unallocated?search=&per_page=10&check_in=&check_out=

    Returns employees without an overlapping active allocation for the
    requested dates (defaulting to today).
    """
    from datetime import date as _date
    search   = request.args.get("search", "").strip() or None
    per_page = min(20, request.args.get("per_page", 10, type=int))
    ci_raw   = request.args.get("check_in", "").strip()
    co_raw   = request.args.get("check_out", "").strip()
    try:
        ci = _date.fromisoformat(ci_raw) if ci_raw else None
        co = _date.fromisoformat(co_raw) if co_raw else None
    except ValueError:
        return _err("Invalid date format (expected YYYY-MM-DD).", 400)
    employees = svc.search_unallocated_employees(
        search=search, per_page=per_page, check_in=ci, check_out=co
    )
    return _ok({"employees": employees})
