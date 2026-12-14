"""
dwellora — Allocation, search, requests and inventory routes (Phases 7–10).

API prefix: /api

SEARCH (Phase 7):
  GET  /api/beds/search                     vacant bed search engine

ALLOCATIONS (Phase 8):
  POST   /api/allocations                   create allocation (manager)
  GET    /api/allocations                   list allocations (manager/admin)
  GET    /api/allocations/<id>              get one
  POST   /api/allocations/<id>/checkin      check-in
  POST   /api/allocations/<id>/checkout     check-out
  POST   /api/allocations/<id>/cancel       cancel
  POST   /api/allocations/transfer          transfer resident

REQUESTS (Phase 9):
  POST   /api/allocation-requests           submit request (resident)
  GET    /api/allocation-requests           list requests (manager: all; resident: own)
  GET    /api/allocation-requests/<id>      get one
  POST   /api/allocation-requests/<id>/approve   approve (manager)
  POST   /api/allocation-requests/<id>/reject    reject  (manager)
  POST   /api/allocation-requests/<id>/cancel    cancel (resident/manager)

INVENTORY (Phase 10):
  GET    /api/allocations/<id>/inventory    list handover items
  POST   /api/allocations/<id>/inventory    add handover item
  PATCH  /api/inventory/<id>/return         record return

HTML PAGES (manager portal):
  GET  /allocations                         allocation list
  GET  /allocations/<id>                    allocation detail
  GET  /allocation-requests                 pending requests dashboard

RESIDENT self-service:
  GET  /resident/my-allocation              current allocation
  GET  /resident/my-requests                own requests
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from flask import Blueprint, jsonify, render_template, request, abort
from flask_login import current_user
from pydantic import ValidationError

from app.services import allocation_service as asvc
from app.services import search_service as ssvc
from utils.auth import admin_required, manager_required, resident_required, log_audit

allocation_bp = Blueprint("allocation", __name__)


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

def _ok(data, status: int = 200):
    return jsonify(data), status


def _err(msg: str, status: int = 400):
    return jsonify({"error": msg}), status


def _j():
    return request.get_json(silent=True) or {}


def _p(name, default=None, type_=str):
    return request.args.get(name, default, type=type_)


def _pages():
    return max(1, _p("page", 1, int)), max(1, min(100, _p("per_page", 20, int)))


def _date(key: str) -> Optional[date]:
    v = _j().get(key) or request.args.get(key)
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except (ValueError, TypeError):
        raise ValueError(f"Invalid date for '{key}': {v!r}")


# =========================================================================== #
# Phase 7 — Vacant bed search                                                 #
# =========================================================================== #

@allocation_bp.get("/api/beds/search")
@resident_required
def search_beds():
    """
    GET /api/beds/search

    Required: check_in (YYYY-MM-DD)
    Optional: check_out, building_id, room_type, gender_eligibility,
              amenities (comma-separated), max_rent, min_rent,
              worksite, page, per_page, sort_by, sort_dir
    """
    ci_raw = request.args.get("check_in")
    if not ci_raw:
        return _err("check_in date is required.", 400)
    try:
        check_in = date.fromisoformat(ci_raw)
    except ValueError:
        return _err("Invalid check_in date.", 400)

    co_raw = request.args.get("check_out")
    check_out = None
    if co_raw:
        try:
            check_out = date.fromisoformat(co_raw)
        except ValueError:
            return _err("Invalid check_out date.", 400)

    amenities_raw = request.args.get("amenities")
    amenities = [a.strip() for a in amenities_raw.split(",") if a.strip()] if amenities_raw else None

    max_rent_raw = request.args.get("max_rent")
    min_rent_raw = request.args.get("min_rent")
    max_rent = Decimal(max_rent_raw) if max_rent_raw else None
    min_rent = Decimal(min_rent_raw) if min_rent_raw else None

    page, per_page = _pages()
    from flask_login import current_user as _cu
    gender_elig = _p("gender_eligibility")
    if _cu.role == "resident" and _cu.employee and _cu.employee.gender:
        # Enforce resident gender eligibility on resident self-service searches
        gender_elig = _cu.employee.gender

    try:
        results, meta = ssvc.search_vacant_beds(
            check_in=check_in,
            check_out=check_out,
            building_id=_p("building_id", type_=int),
            room_type=_p("room_type"),
            gender_eligibility=gender_elig,
            amenities=amenities,
            max_rent=max_rent,
            min_rent=min_rent,
            worksite=_p("worksite"),
            page=page,
            per_page=per_page,
            sort_by=_p("sort_by", "monthly_rent"),
            sort_dir=_p("sort_dir", "asc"),
        )
        return _ok({"beds": results, "meta": meta})
    except ValueError as e:
        return _err(str(e), 400)


# HTML search page
@allocation_bp.get("/beds/search")
@resident_required
def search_beds_page():
    from app.services.inventory_service import list_buildings
    from flask_login import current_user
    from utils.auth import get_assigned_building_ids
    # Residents get their own request-based view; managers get the allocate view
    if current_user.role == "resident":
        buildings, _ = list_buildings(page=1, per_page=100, is_active=True)
        return render_template("resident/find_bed.html", buildings=buildings)
    buildings, _ = list_buildings(
        page=1, per_page=100, is_active=True,
        building_ids=get_assigned_building_ids(current_user),
    )
    return render_template("shared/bed_search.html", buildings=buildings)


# =========================================================================== #
# Phase 8 — Allocations CRUD                                                  #
# =========================================================================== #

@allocation_bp.post("/api/allocations")
@manager_required
def api_create_allocation():
    body = _j()
    try:
        ci = date.fromisoformat(body["check_in_date"])
        co = date.fromisoformat(body["check_out_date"]) if body.get("check_out_date") else None
        alloc = asvc.create_allocation(
            employee_id=int(body["employee_id"]),
            bed_id=int(body["bed_id"]),
            check_in_date=ci,
            check_out_date=co,
            actor_id=current_user.id,
        )
        log_audit("create", "Allocation", alloc["id"],
                  f"Manager allocated employee {body['employee_id']} to bed {body['bed_id']}")
        return _ok(alloc, 201)
    except (KeyError, ValueError) as e:
        return _err(str(e), 400)


@allocation_bp.get("/api/allocations")
@manager_required
def api_list_allocations():
    page, per_page = _pages()
    items, meta = asvc.list_allocations(
        employee_id=_p("employee_id", type_=int),
        status=_p("status"),
        building_id=_p("building_id", type_=int),
        page=page, per_page=per_page,
    )
    return _ok({"allocations": items, "meta": meta})


@allocation_bp.get("/api/allocations/<int:allocation_id>")
@resident_required
def api_get_allocation(allocation_id: int):
    # Residents may only view their own
    try:
        alloc = asvc.get_allocation(allocation_id)
    except ValueError as e:
        return _err(str(e), 404)
    if current_user.role == "resident":
        emp = current_user.employee
        if emp is None or alloc["employee_id"] != emp.id:
            abort(403)
    return _ok(alloc)


@allocation_bp.post("/api/allocations/<int:allocation_id>/checkin")
@manager_required
def api_checkin(allocation_id: int):
    from datetime import datetime, timezone
    body = request.get_json(silent=True) or {}
    actual_dt = None
    try:
        raw_dt = body.get("actual_check_in") or body.get("check_in_date")
        if raw_dt:
            if len(str(raw_dt)) == 10:
                d = date.fromisoformat(str(raw_dt))
                actual_dt = (
                    datetime.now(timezone.utc)
                    if d == date.today()
                    else datetime.combine(d, datetime.min.time(), tzinfo=timezone.utc)
                )
            else:
                actual_dt = datetime.fromisoformat(str(raw_dt))
                if actual_dt.tzinfo is None:
                    actual_dt = actual_dt.replace(tzinfo=timezone.utc)

        alloc = asvc.confirm_checkin(allocation_id, current_user.id, actual_date=actual_dt)

        handover_date = date.fromisoformat(str(raw_dt)[:10]) if raw_dt else date.today()
        for item in body.get("handover_items") or []:
            name = (item.get("item_name") or "").strip()
            if not name:
                continue
            asvc.add_handover_item(
                allocation_id=allocation_id,
                item_name=name,
                quantity=int(item.get("quantity", 1)),
                condition=item.get("condition", "good"),
                handover_date=handover_date,
                notes=item.get("notes"),
                employee_id=alloc["employee_id"],
                acknowledged=bool(item.get("acknowledged", False)),
            )

        log_audit("check_in", "Allocation", allocation_id, "Check-in confirmed.")
        return _ok(alloc)
    except (ValueError, KeyError, TypeError) as e:
        return _err(str(e), 400)


@allocation_bp.post("/api/allocations/<int:allocation_id>/checkout")
@manager_required
def api_checkout(allocation_id: int):
    from datetime import datetime, timezone
    from app.extensions import db
    from app.models.allocation import Allocation
    body = request.get_json(silent=True) or {}
    actual_dt = None
    try:
        raw_dt = body.get("actual_check_out") or body.get("check_out_date")
        if raw_dt:
            if len(str(raw_dt)) == 10:
                d = date.fromisoformat(str(raw_dt))
                existing = db.session.get(Allocation, allocation_id)
                if existing and existing.actual_check_in and d == existing.actual_check_in.date():
                    actual_dt = max(datetime.now(timezone.utc), existing.actual_check_in)
                else:
                    actual_dt = datetime.combine(d, datetime.min.time(), tzinfo=timezone.utc)
            else:
                actual_dt = datetime.fromisoformat(str(raw_dt))
                if actual_dt.tzinfo is None:
                    actual_dt = actual_dt.replace(tzinfo=timezone.utc)

        alloc = asvc.confirm_checkout(allocation_id, current_user.id, actual_date=actual_dt)

        return_date = date.fromisoformat(str(raw_dt)[:10]) if raw_dt else date.today()
        for ret in body.get("returns") or []:
            hid = ret.get("handover_id")
            if not hid:
                continue
            asvc.record_return(
                handover_id=int(hid),
                condition_at_return=ret.get("condition_at_return", "good"),
                return_date=return_date,
                return_notes=ret.get("return_notes"),
            )

        log_audit("check_out", "Allocation", allocation_id, "Check-out confirmed.")
        return _ok(alloc)
    except (ValueError, KeyError, TypeError) as e:
        return _err(str(e), 400)


@allocation_bp.post("/api/allocations/<int:allocation_id>/cancel")
@manager_required
def api_cancel_allocation(allocation_id: int):
    body = _j()
    try:
        alloc = asvc.cancel_allocation(
            allocation_id, current_user.id, body.get("reason", "")
        )
        log_audit("update", "Allocation", allocation_id, "Allocation cancelled.")
        return _ok(alloc)
    except ValueError as e:
        return _err(str(e), 400)


@allocation_bp.post("/api/allocations/transfer")
@manager_required
def api_transfer():
    body = _j()
    try:
        td = date.fromisoformat(body["transfer_date"])
        co = date.fromisoformat(body["new_check_out"]) if body.get("new_check_out") else None
        result = asvc.transfer_resident(
            allocation_id=int(body["allocation_id"]),
            new_bed_id=int(body["new_bed_id"]),
            transfer_date=td,
            new_check_out=co,
            actor_id=current_user.id,
            reason=body.get("reason", ""),
        )
        log_audit("transfer", "Allocation", body["allocation_id"],
                  f"Transfer to bed {body['new_bed_id']}")
        return _ok(result, 201)
    except (KeyError, ValueError) as e:
        return _err(str(e), 400)


# =========================================================================== #
# Phase 9 — Allocation requests                                               #
# =========================================================================== #

@allocation_bp.post("/api/allocation-requests")
@resident_required
def api_submit_request():
    body = _j()
    emp = current_user.employee
    if emp is None:
        return _err("No employee record linked to your account.", 400)

    # Residents can only submit for themselves
    if current_user.role == "resident":
        body["employee_id"] = emp.id
    elif "employee_id" not in body:
        return _err("employee_id is required.", 400)

    try:
        ci = date.fromisoformat(body["requested_check_in"])  if body.get("requested_check_in")  else None
        co = date.fromisoformat(body["requested_check_out"]) if body.get("requested_check_out") else None
        req = asvc.submit_request(
            employee_id=int(body["employee_id"]),
            preferred_building_id=body.get("preferred_building_id"),
            requested_room_type=body.get("requested_room_type"),
            requested_check_in=ci,
            requested_check_out=co,
            preferences=body.get("preferences"),
            requested_bed_id=body.get("requested_bed_id"),
        )
        return _ok(req, 201)
    except (KeyError, ValueError) as e:
        return _err(str(e), 400)


@allocation_bp.get("/api/allocation-requests")
@resident_required
def api_list_requests():
    page, per_page = _pages()
    if current_user.role == "resident":
        emp = current_user.employee
        emp_id = emp.id if emp else -1
    else:
        emp_id = _p("employee_id", type_=int)

    items, meta = asvc.list_requests(
        employee_id=emp_id,
        status=_p("status"),
        page=page, per_page=per_page,
    )
    return _ok({"requests": items, "meta": meta})


@allocation_bp.get("/api/allocation-requests/<int:request_id>")
@resident_required
def api_get_request(request_id: int):
    try:
        req = asvc.get_request(request_id)
    except ValueError as e:
        return _err(str(e), 404)
    if current_user.role == "resident":
        emp = current_user.employee
        if emp is None or req["employee_id"] != emp.id:
            abort(403)
    return _ok(req)


@allocation_bp.post("/api/allocation-requests/<int:request_id>/approve")
@manager_required
def api_approve_request(request_id: int):
    body = _j()
    try:
        req_existing = asvc.get_request(request_id)
        bed_raw = body.get("bed_id") or req_existing.get("requested_bed_id")
        if not bed_raw:
            return _err("bed_id is required.", 400)
        ci_raw = body.get("check_in_date") or req_existing.get("requested_check_in")
        if not ci_raw:
            return _err("check_in_date is required.", 400)
        co_raw = body.get("check_out_date") if "check_out_date" in body else req_existing.get("requested_check_out")
        ci = date.fromisoformat(str(ci_raw))
        co = date.fromisoformat(str(co_raw)) if co_raw else None
        result = asvc.approve_request(
            request_id=request_id,
            manager_id=current_user.id,
            bed_id=int(bed_raw),
            check_in_date=ci,
            check_out_date=co,
        )
        log_audit("approve", "AllocationRequest", request_id,
                  f"Request {request_id} approved, allocation {result['allocation']['id']} created.")
        return _ok(result)
    except (KeyError, ValueError) as e:
        return _err(str(e), 400)


@allocation_bp.post("/api/allocation-requests/<int:request_id>/reject")
@manager_required
def api_reject_request(request_id: int):
    body = _j()
    try:
        req = asvc.reject_request(
            request_id, current_user.id,
            body.get("reason", "")
        )
        log_audit("reject", "AllocationRequest", request_id, f"Request rejected.")
        return _ok(req)
    except ValueError as e:
        return _err(str(e), 400)


@allocation_bp.post("/api/allocation-requests/<int:request_id>/cancel")
@resident_required
def api_cancel_request(request_id: int):
    emp = current_user.employee
    if emp is None:
        return _err("No employee record.", 400)
    # Managers can cancel any; residents only their own (enforced in service)
    actor_emp_id = emp.id if current_user.role == "resident" else emp.id
    try:
        req = asvc.cancel_request(request_id, actor_emp_id)
        return _ok(req)
    except ValueError as e:
        return _err(str(e), 400 if "status" in str(e) else 403)


# =========================================================================== #
# Phase 10 — Inventory handover                                               #
# =========================================================================== #

@allocation_bp.get("/api/allocations/<int:allocation_id>/inventory")
@resident_required
def api_list_inventory(allocation_id: int):
    try:
        items = asvc.list_handovers(allocation_id)
        return _ok({"items": items})
    except ValueError as e:
        return _err(str(e), 404)


@allocation_bp.post("/api/allocations/<int:allocation_id>/inventory")
@manager_required
def api_add_inventory(allocation_id: int):
    body = _j()
    try:
        hd = date.fromisoformat(body["handover_date"])
        item = asvc.add_handover_item(
            allocation_id=allocation_id,
            item_name=body["item_name"],
            quantity=int(body.get("quantity", 1)),
            condition=body.get("condition", "good"),
            handover_date=hd,
            notes=body.get("notes"),
            employee_id=body.get("employee_id"),
            acknowledged=bool(body.get("acknowledged", False)),
        )
        return _ok(item, 201)
    except (KeyError, ValueError) as e:
        return _err(str(e), 400)


@allocation_bp.patch("/api/inventory/<int:handover_id>/return")
@manager_required
def api_record_return(handover_id: int):
    body = _j()
    try:
        rd = date.fromisoformat(body["return_date"])
        item = asvc.record_return(
            handover_id=handover_id,
            condition_at_return=body["condition_at_return"],
            return_date=rd,
            return_notes=body.get("return_notes"),
        )
        return _ok(item)
    except (KeyError, ValueError) as e:
        return _err(str(e), 400)


# =========================================================================== #
# HTML pages                                                                   #
# =========================================================================== #

@allocation_bp.get("/allocations")
@manager_required
def allocation_list_page():
    page, per_page = _pages()
    items, meta = asvc.list_allocations(
        status=request.args.get("status"),
        page=page, per_page=per_page,
    )
    return render_template("manager/allocation_list.html",
                           allocations=items, meta=meta,
                           status_filter=request.args.get("status", ""))


@allocation_bp.get("/allocations/<int:allocation_id>")
@manager_required
def allocation_detail_page(allocation_id: int):
    try:
        alloc = asvc.get_allocation(allocation_id)
    except ValueError:
        abort(404)
    handovers = asvc.list_handovers(allocation_id)
    return render_template("manager/allocation_detail.html",
                           alloc=alloc, handovers=handovers)


@allocation_bp.get("/allocation-requests")
@manager_required
def requests_dashboard():
    page, per_page = _pages()
    items, meta = asvc.list_requests(
        status=request.args.get("status", "pending") or None,
        page=page, per_page=per_page,
    )
    return render_template("manager/allocation_requests.html",
                           requests=items, meta=meta,
                           status_filter=request.args.get("status", "pending"))


# Resident self-service HTML
@allocation_bp.get("/resident/my-allocation")
@resident_required
def resident_my_allocation():
    emp = current_user.employee
    alloc = asvc.get_active_allocation_for_employee(emp.id) if emp else None
    handovers = asvc.list_handovers(alloc["id"]) if alloc else []
    return render_template("resident/my_allocation.html",
                           alloc=alloc, handovers=handovers)


@allocation_bp.get("/resident/my-requests")
@resident_required
def resident_my_requests():
    emp = current_user.employee
    if emp is None:
        return render_template("resident/my_requests.html", requests=[], meta={})
    items, meta = asvc.list_requests(employee_id=emp.id)
    return render_template("resident/my_requests.html", requests=items, meta=meta)
