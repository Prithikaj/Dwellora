"""
dwellora — Excel bulk import routes (Phase 19).

GET  /admin/employees/import           import page (HTML)
GET  /api/employees/import/template    download Excel template
POST /api/employees/import/parse       validate file, return preview
POST /api/employees/import/confirm     commit valid rows
"""

from flask import Blueprint, jsonify, render_template, request, Response
from flask_login import current_user

from app.services import import_service as isvc
from utils.auth import admin_required, log_audit

import_bp = Blueprint("import_routes", __name__)


def _ok(data, status=200):
    return jsonify(data), status


def _err(msg, status=400):
    return jsonify({"error": msg}), status


@import_bp.get("/admin/employees/import")
@admin_required
def import_page():
    return render_template("admin/import.html")


@import_bp.get("/api/employees/import/template")
@admin_required
def download_template():
    xlsx = isvc.generate_template_bytes()
    return Response(
        xlsx,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=dwellora_employee_template.xlsx"},
    )


@import_bp.post("/api/employees/import/parse")
@admin_required
def parse_import():
    if "file" not in request.files:
        return _err("No file uploaded.", 400)
    f = request.files["file"]
    if not f.filename.endswith((".xlsx", ".xls")):
        return _err("Only .xlsx / .xls files are accepted.", 400)
    result = isvc.parse_excel(f)
    if result.get("error"):
        return _err(result["error"], 400)
    # Serialise dates for JSON
    def _ser(row):
        d = {}
        for k, v in row["data"].items():
            from datetime import date
            d[k] = str(v) if isinstance(v, date) else v
        return {"row": row["row"], "data": d}

    return _ok({
        "total":         result["total"],
        "valid_count":   result["valid_count"],
        "invalid_count": result["invalid_count"],
        "valid_rows":    [_ser(r) for r in result["valid_rows"]],
        "invalid_rows":  [
            {"row": r["row"], "errors": r["errors"],
             "data": {k: str(v) if hasattr(v,"isoformat") else v
                      for k,v in r["data"].items()}}
            for r in result["invalid_rows"]
        ],
    })


@import_bp.post("/api/employees/import/confirm")
@admin_required
def confirm_import():
    body = request.get_json(silent=True) or {}
    valid_rows = body.get("valid_rows", [])
    if not valid_rows:
        return _err("No valid rows to import.", 400)
    # Rehydrate dates
    from datetime import date
    for entry in valid_rows:
        d = entry.get("data", {})
        for field in ("contract_start_date", "contract_end_date",
                      "visa_expiry_date", "id_expiry_date"):
            v = d.get(field)
            if v and isinstance(v, str):
                try:
                    d[field] = date.fromisoformat(v)
                except ValueError:
                    d[field] = None

    result = isvc.confirm_import(valid_rows)
    if result.get("error"):
        return _err(result["error"], 500)
    log_audit(
        "create", "Employee", None,
        f"Bulk import: {result['imported']} employees imported by {current_user.email}",
    )
    return _ok(result, 201)
