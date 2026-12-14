"""
dwellora — Billing routes (Phase 12).

API (prefix /api/billing):
  Rent configurations:
    GET    /api/billing/rent-configs         list configs
    POST   /api/billing/rent-configs         create config (admin)
    PATCH  /api/billing/rent-configs/<id>    update config (admin)

  Monthly charges:
    GET    /api/billing/charges              list charges (manager)
    POST   /api/billing/charges/generate     generate for one employee
    POST   /api/billing/charges/bulk         bulk generate (manager)
    PATCH  /api/billing/charges/<id>/adjust  add charge/deduction (manager)

  Statements:
    GET    /api/billing/statements           list (manager: all; resident: own)
    GET    /api/billing/statements/<id>      get one
    POST   /api/billing/statements/generate  generate draft
    POST   /api/billing/statements/<id>/issue   issue
    POST   /api/billing/statements/<id>/paid    mark paid
    POST   /api/billing/statements/<id>/deduct  mark deducted
    POST   /api/billing/statements/<id>/cancel  cancel

HTML pages:
  GET  /billing                 manager statement list
  GET  /billing/<id>            manager statement detail
  GET  /resident/statements     resident statement list
  GET  /resident/statements/<id> resident statement detail
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Optional

from flask import Blueprint, jsonify, render_template, request, abort
from flask_login import current_user

from app.services import billing_service as svc
from app.models.billing import STATEMENT_STATUSES, CHARGE_TYPES, DEDUCTION_TYPES
from utils.auth import admin_required, manager_required, resident_required, log_audit

billing_bp = Blueprint("billing", __name__)


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

def _ok(data, status: int = 200):
    return jsonify(data), status


def _err(msg: str, status: int = 400):
    return jsonify({"error": msg}), status


def _j():
    return request.get_json(silent=True) or {}


def _pages():
    page     = max(1, request.args.get("page",     1,  type=int))
    per_page = max(1, min(100, request.args.get("per_page", 20, type=int)))
    return page, per_page


def _dec(val) -> Optional[Decimal]:
    if val is None:
        return None
    try:
        return Decimal(str(val))
    except (InvalidOperation, ValueError):
        return None


# =========================================================================== #
# Rent configurations                                                          #
# =========================================================================== #

@billing_bp.get("/api/billing/rent-configs")
@manager_required
def api_list_configs():
    active_only = request.args.get("active_only", "false").lower() == "true"
    return _ok({"configs": svc.list_rent_configs(active_only=active_only)})


@billing_bp.post("/api/billing/rent-configs")
@admin_required
def api_create_config():
    body = _j()
    try:
        cfg = svc.create_rent_config(body, current_user.id)
        log_audit("create", "RentConfiguration", cfg["id"],
                  f"Rent config created for room_type={cfg['room_type']}")
        return _ok(cfg, 201)
    except ValueError as e:
        return _err(str(e), 400)


@billing_bp.patch("/api/billing/rent-configs/<int:config_id>")
@admin_required
def api_update_config(config_id: int):
    body = _j()
    try:
        cfg = svc.update_rent_config(config_id, body, current_user.id)
        log_audit("update", "RentConfiguration", config_id, "Rent config updated.")
        return _ok(cfg)
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 400)


# =========================================================================== #
# Monthly charges                                                              #
# =========================================================================== #

@billing_bp.get("/api/billing/charges")
@manager_required
def api_list_charges():
    page, per_page = _pages()
    items, meta = svc.list_charges(
        employee_id=request.args.get("employee_id", type=int),
        year=request.args.get("year",  type=int),
        month=request.args.get("month", type=int),
        page=page, per_page=per_page,
    )
    return _ok({"charges": items, "meta": meta})


@billing_bp.post("/api/billing/charges/generate")
@manager_required
def api_generate_charge():
    body = _j()
    try:
        c = svc.generate_charge_for_employee(
            employee_id=int(body["employee_id"]),
            year=int(body["year"]),
            month=int(body["month"]),
            actor_id=current_user.id,
            force=bool(body.get("force", False)),
        )
        log_audit("create", "MonthlyCharge", c["id"],
                  f"Charge generated for emp {body['employee_id']} "
                  f"{body['year']}-{body['month']:02d}")
        return _ok(c, 201)
    except (KeyError, ValueError) as e:
        return _err(str(e), 400)


@billing_bp.post("/api/billing/charges/bulk")
@manager_required
def api_bulk_generate():
    body = _j()
    try:
        result = svc.bulk_generate_charges(
            year=int(body["year"]),
            month=int(body["month"]),
            actor_id=current_user.id,
            building_id=body.get("building_id"),
        )
        log_audit("create", "MonthlyCharge", None,
                  f"Bulk charges generated {body['year']}-{body['month']:02d}: "
                  f"{result['generated']} created.")
        return _ok(result, 201)
    except (KeyError, ValueError) as e:
        return _err(str(e), 400)


@billing_bp.patch("/api/billing/charges/<int:charge_id>/adjust")
@manager_required
def api_adjust_charge(charge_id: int):
    """
    Add an additional charge or deduction.
    Body: { type: "charge"|"deduction", amount, charge_type/deduction_type, notes }
    """
    body      = _j()
    adj_type  = body.get("type")          # "charge" or "deduction"
    amount    = _dec(body.get("amount"))
    notes     = body.get("notes", "")

    if amount is None or amount <= 0:
        return _err("amount must be a positive number.", 400)
    try:
        if adj_type == "charge":
            c = svc.add_additional_charge(
                charge_id, amount,
                body.get("charge_type", "other"),
                notes, current_user.id,
            )
        elif adj_type == "deduction":
            c = svc.add_deduction(
                charge_id, amount,
                body.get("deduction_type", "adjustment"),
                notes, current_user.id,
            )
        else:
            return _err("type must be 'charge' or 'deduction'.", 400)
        log_audit("update", "MonthlyCharge", charge_id,
                  f"{adj_type} adjustment: {amount}")
        return _ok(c)
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 400)


# =========================================================================== #
# Statements                                                                   #
# =========================================================================== #

@billing_bp.get("/api/billing/statements")
@resident_required
def api_list_statements():
    page, per_page = _pages()
    role = current_user.role

    emp_id = None
    if role == "resident":
        emp = current_user.employee
        emp_id = emp.id if emp else -1
    else:
        emp_id = request.args.get("employee_id", type=int)

    items, meta = svc.list_statements(
        employee_id=emp_id,
        status=request.args.get("status"),
        year=request.args.get("year",  type=int),
        month=request.args.get("month", type=int),
        page=page, per_page=per_page,
    )
    return _ok({"statements": items, "meta": meta})


@billing_bp.get("/api/billing/statements/<int:statement_id>")
@resident_required
def api_get_statement(statement_id: int):
    try:
        s = svc.get_statement(statement_id)
    except ValueError as e:
        return _err(str(e), 404)
    # Residents: own only
    if current_user.role == "resident":
        emp = current_user.employee
        if emp is None or s["employee_id"] != emp.id:
            abort(403)
    return _ok(s)


@billing_bp.post("/api/billing/statements/generate")
@manager_required
def api_generate_statement():
    body = _j()
    try:
        s = svc.generate_statement(
            employee_id=int(body["employee_id"]),
            year=int(body["year"]),
            month=int(body["month"]),
            actor_id=current_user.id,
        )
        log_audit("create", "Statement", s["id"],
                  f"Statement generated {body['year']}-{body['month']:02d}")
        return _ok(s, 201)
    except (KeyError, ValueError) as e:
        return _err(str(e), 400)


@billing_bp.post("/api/billing/statements/<int:statement_id>/issue")
@manager_required
def api_issue_statement(statement_id: int):
    try:
        s = svc.issue_statement(statement_id, current_user.id)
        log_audit("update", "Statement", statement_id, "Statement issued.")
        return _ok(s)
    except ValueError as e:
        return _err(str(e), 400)


@billing_bp.post("/api/billing/statements/<int:statement_id>/paid")
@manager_required
def api_mark_paid(statement_id: int):
    try:
        return _ok(svc.mark_paid(statement_id, current_user.id))
    except ValueError as e:
        return _err(str(e), 400)


@billing_bp.post("/api/billing/statements/<int:statement_id>/deduct")
@manager_required
def api_mark_deducted(statement_id: int):
    try:
        return _ok(svc.mark_deducted(statement_id, current_user.id))
    except ValueError as e:
        return _err(str(e), 400)


@billing_bp.post("/api/billing/statements/<int:statement_id>/cancel")
@manager_required
def api_cancel_statement(statement_id: int):
    body = _j()
    try:
        s = svc.cancel_statement(statement_id, current_user.id, body.get("notes", ""))
        log_audit("update", "Statement", statement_id, "Statement cancelled.")
        return _ok(s)
    except ValueError as e:
        return _err(str(e), 400)


# =========================================================================== #
# HTML — Manager                                                               #
# =========================================================================== #

@billing_bp.get("/billing")
@manager_required
def billing_list():
    from app.services.inventory_service import list_buildings
    page, per_page = _pages()
    year_q  = request.args.get("year",  type=int)
    month_q = request.args.get("month", type=int)
    items, meta = svc.list_statements(
        status=request.args.get("status"),
        year=year_q,
        month=month_q,
        page=page, per_page=per_page,
    )
    charges, charge_meta = svc.list_charges(
        year=year_q,
        month=month_q,
        page=1, per_page=50,
    )
    rent_configs = svc.list_rent_configs() if current_user.role == "admin" else []
    buildings, _ = list_buildings(page=1, per_page=100, is_active=True) if current_user.role == "admin" else ([], {})
    return render_template(
        "manager/billing_list.html",
        statements=items, meta=meta,
        charges=charges, charge_meta=charge_meta,
        rent_configs=rent_configs,
        buildings=buildings,
        status_filter=request.args.get("status", ""),
        year_filter=request.args.get("year", ""),
        month_filter=request.args.get("month", ""),
        STATUSES=list(STATEMENT_STATUSES),
        CHARGE_TYPES=list(CHARGE_TYPES),
        DEDUCTION_TYPES=list(DEDUCTION_TYPES),
    )


@billing_bp.get("/billing/<int:statement_id>")
@manager_required
def billing_detail(statement_id: int):
    try:
        stmt = svc.get_statement(statement_id)
    except ValueError:
        abort(404)
    charges, _ = svc.list_charges(
        employee_id=stmt["employee_id"],
        year=stmt["billing_year"],
        month=stmt["billing_month"],
    )
    return render_template("manager/billing_detail.html",
                           stmt=stmt, charges=charges)


# =========================================================================== #
# HTML — Resident                                                              #
# =========================================================================== #

@billing_bp.get("/resident/statements")
@resident_required
def resident_statements():
    emp = current_user.employee
    if emp is None:
        return render_template("resident/statements.html",
                               statements=[], charges=[], meta={})
    items, meta = svc.list_statements(employee_id=emp.id, per_page=50)
    charges, _  = svc.list_charges(employee_id=emp.id, page=1, per_page=50)
    return render_template("resident/statements.html",
                           statements=items, charges=charges, meta=meta)


@billing_bp.get("/resident/statements/<int:statement_id>")
@resident_required
def resident_statement_detail(statement_id: int):
    try:
        stmt = svc.get_statement(statement_id)
    except ValueError:
        abort(404)
    emp = current_user.employee
    if emp is None or stmt["employee_id"] != emp.id:
        abort(403)
    charges, _ = svc.list_charges(
        employee_id=emp.id,
        year=stmt["billing_year"],
        month=stmt["billing_month"],
    )
    return render_template("resident/statement_detail.html",
                           stmt=stmt, charges=charges)
