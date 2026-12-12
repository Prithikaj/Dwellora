"""
dwellora — Document expiry alert routes (Phase 20).

GET  /api/expiry                   list expiring documents (admin/manager)
POST /api/expiry/process           run reminder processing (admin)
GET  /admin/expiry                 admin expiry dashboard (HTML)
GET  /resident/documents           resident: own document expiry (HTML)
"""

from flask import Blueprint, jsonify, render_template, request, abort
from flask_login import current_user

from app.services import expiry_service as esvc
from utils.auth import admin_required, manager_required, resident_required, log_audit

expiry_bp = Blueprint("expiry", __name__)


def _ok(data, status=200):
    return jsonify(data), status


def _err(msg, status=400):
    return jsonify({"error": msg}), status


@expiry_bp.get("/api/expiry")
@manager_required
def api_list_expiring():
    days      = request.args.get("days",       60,   type=int)
    doc_type  = request.args.get("doc_type")
    building  = request.args.get("building_id", type=int)
    dept      = request.args.get("department")
    include_x = request.args.get("include_expired", "true").lower() == "true"
    results   = esvc.list_expiring_documents(
        days_ahead=days, doc_type=doc_type, building_id=building,
        department=dept, include_expired=include_x,
    )
    return _ok({"documents": results, "total": len(results)})


@expiry_bp.post("/api/expiry/process")
@admin_required
def api_process_reminders():
    body    = request.get_json(silent=True) or {}
    dry_run = bool(body.get("dry_run", False))
    result  = esvc.process_expiry_reminders(dry_run=dry_run)
    if not dry_run:
        log_audit("create", "ExpiryReminder", None,
                  f"Expiry reminders processed: {result['sent']} sent.")
    return _ok(result)


@expiry_bp.get("/admin/expiry")
@admin_required
def admin_expiry_page():
    documents = esvc.list_expiring_documents(days_ahead=60)
    return render_template("admin/expiry.html", documents=documents)


@expiry_bp.get("/resident/documents")
@resident_required
def resident_documents():
    emp = current_user.employee
    if emp is None:
        return render_template("resident/documents.html", documents=[], employee=None)
    docs = esvc.list_expiring_documents(days_ahead=365, include_expired=True)
    own  = [d for d in docs if d["employee_id"] == emp.id]
    return render_template("resident/documents.html",
                           documents=own, employee=emp)
