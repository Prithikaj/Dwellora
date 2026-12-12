"""
dwellora — Maintenance routes (Phase 11).

HTML pages:
  GET  /maintenance                manager list + filter
  GET  /maintenance/<id>           manager detail
  GET  /resident/maintenance       resident: own requests
  GET  /resident/maintenance/new   raise a new request

API (prefix /api/maintenance):
  GET    /api/maintenance                      list requests
  POST   /api/maintenance                      raise request (resident/manager)
  GET    /api/maintenance/<id>                 get one
  POST   /api/maintenance/<id>/assign          assign technician (manager)
  POST   /api/maintenance/<id>/in-progress     mark in-progress (tech/manager)
  POST   /api/maintenance/<id>/resolve         mark resolved (tech/manager)
  POST   /api/maintenance/<id>/close           close (manager)
  POST   /api/maintenance/<id>/reopen          reopen (manager)
  PATCH  /api/maintenance/<id>/priority        update priority (manager)
  GET    /api/maintenance/<id>/history         status history
  POST   /api/maintenance/classify             AI classification
  GET    /api/maintenance/overdue              overdue requests

Technicians:
  GET    /api/technicians          list
  POST   /api/technicians          create (admin)
  GET    /api/technicians/<id>     get one
  PATCH  /api/technicians/<id>     update (admin/manager)

Image upload:
  POST   /api/maintenance/upload   upload image (resident/manager)
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from flask import (
    Blueprint, jsonify, render_template,
    request, abort, current_app,
)
from flask_login import current_user
from werkzeug.utils import secure_filename

from app.services import maintenance_service as svc
from app.services.inventory_service import list_buildings
from app.extensions import db
from utils.auth import admin_required, manager_required, resident_required, log_audit

maintenance_bp = Blueprint("maintenance", __name__)

ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "gif", "webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB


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


def _allowed_image(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_IMAGE_EXTENSIONS


# --------------------------------------------------------------------------- #
# Image upload                                                                 #
# --------------------------------------------------------------------------- #

@maintenance_bp.post("/api/maintenance/upload")
@resident_required
def upload_image():
    """
    POST /api/maintenance/upload

    Accepts multipart/form-data with field 'image'.
    Returns { path: "uploads/maintenance/<filename>" }.
    """
    if "image" not in request.files:
        return _err("No image file provided.", 400)

    file = request.files["image"]
    if file.filename == "":
        return _err("No file selected.", 400)
    if not _allowed_image(file.filename):
        return _err(f"File type not allowed. Use: {', '.join(ALLOWED_IMAGE_EXTENSIONS)}.", 400)

    # Check size
    file.seek(0, 2)
    size = file.tell()
    file.seek(0)
    if size > MAX_IMAGE_BYTES:
        return _err("Image exceeds 5 MB limit.", 400)

    upload_dir = Path(current_app.config["UPLOAD_FOLDER"]) / "maintenance"
    upload_dir.mkdir(parents=True, exist_ok=True)

    ext      = secure_filename(file.filename).rsplit(".", 1)[1].lower()
    filename = f"{uuid.uuid4().hex}.{ext}"
    save_path = upload_dir / filename
    file.save(str(save_path))

    relative_path = f"uploads/maintenance/{filename}"
    return _ok({"path": relative_path}, 201)


# --------------------------------------------------------------------------- #
# AI classification                                                            #
# --------------------------------------------------------------------------- #

@maintenance_bp.post("/api/maintenance/classify")
@resident_required
def classify():
    """
    POST /api/maintenance/classify
    Body: { description: "..." }
    Returns AI-suggested category, priority, summary.
    """
    body = _j()
    description = (body.get("description") or "").strip()
    if len(description) < 10:
        return _err("description must be at least 10 characters.", 400)
    result = svc.classify_complaint(description)
    return _ok(result)


# --------------------------------------------------------------------------- #
# Maintenance requests API                                                     #
# --------------------------------------------------------------------------- #

@maintenance_bp.get("/api/maintenance")
@resident_required
def api_list():
    """
    GET /api/maintenance

    Managers see all; residents see only their own.
    Query params: building_id, room_id, category, priority, status,
                  page, per_page, sort_by, sort_dir
    """
    page, per_page = _pages()
    role = current_user.role

    emp_id = None
    if role == "resident":
        emp = current_user.employee
        emp_id = emp.id if emp else -1

    items, meta = svc.list_requests(
        employee_id=emp_id,
        building_id=request.args.get("building_id", type=int),
        room_id=request.args.get("room_id", type=int),
        category=request.args.get("category"),
        priority=request.args.get("priority"),
        status=request.args.get("status"),
        page=page, per_page=per_page,
        sort_by=request.args.get("sort_by", "created_at"),
        sort_dir=request.args.get("sort_dir", "desc"),
    )
    return _ok({"requests": items, "meta": meta})


@maintenance_bp.post("/api/maintenance")
@resident_required
def api_raise():
    """POST /api/maintenance — raise a request."""
    body = _j()
    role = current_user.role
    emp  = current_user.employee

    # Employee ID: resident uses own; manager may specify
    if role == "resident":
        if emp is None:
            return _err("No employee record linked to your account.", 400)
        employee_id = emp.id
    else:
        employee_id = body.get("employee_id")
        if not employee_id:
            if emp:
                employee_id = emp.id
            else:
                return _err("employee_id is required.", 400)

    try:
        req = svc.raise_request(
            employee_id=int(employee_id),
            room_id=int(body["room_id"]),
            category=body.get("category", "other"),
            description=body.get("description", ""),
            priority=body.get("priority", "medium"),
            image_path=body.get("image_path"),
            actor_role=role,
        )
        log_audit("create", "MaintenanceRequest", req["id"],
                  f"Maintenance request raised by {current_user.email}")
        return _ok(req, 201)
    except (KeyError, ValueError) as e:
        return _err(str(e), 400)


@maintenance_bp.get("/api/maintenance/<int:request_id>")
@resident_required
def api_get(request_id: int):
    """GET /api/maintenance/<id> — residents see only their own."""
    try:
        req = svc.get_request(request_id)
    except ValueError as e:
        return _err(str(e), 404)

    if current_user.role == "resident":
        emp = current_user.employee
        if emp is None or req["employee_id"] != emp.id:
            abort(403)
    return _ok(req)


@maintenance_bp.post("/api/maintenance/<int:request_id>/assign")
@manager_required
def api_assign(request_id: int):
    """POST /api/maintenance/<id>/assign — assign technician."""
    body = _j()
    if not body.get("technician_id"):
        return _err("technician_id is required.", 400)
    try:
        req = svc.assign_technician(
            request_id=request_id,
            technician_id=int(body["technician_id"]),
            actor_id=current_user.id,
            notes=body.get("notes"),
        )
        log_audit("update", "MaintenanceRequest", request_id,
                  f"Assigned to technician {body['technician_id']}")
        return _ok(req)
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 400)


@maintenance_bp.post("/api/maintenance/<int:request_id>/in-progress")
@resident_required
def api_in_progress(request_id: int):
    body = _j()
    try:
        return _ok(svc.mark_in_progress(request_id, current_user.id,
                                         body.get("notes", "")))
    except ValueError as e:
        return _err(str(e), 400)


@maintenance_bp.post("/api/maintenance/<int:request_id>/resolve")
@resident_required
def api_resolve(request_id: int):
    body = _j()
    try:
        req = svc.mark_resolved(request_id, current_user.id,
                                 body.get("notes", ""))
        log_audit("update", "MaintenanceRequest", request_id, "Marked resolved.")
        return _ok(req)
    except ValueError as e:
        return _err(str(e), 400)


@maintenance_bp.post("/api/maintenance/<int:request_id>/close")
@manager_required
def api_close(request_id: int):
    body = _j()
    try:
        return _ok(svc.close_request(request_id, current_user.id,
                                      body.get("notes", "")))
    except ValueError as e:
        return _err(str(e), 400)


@maintenance_bp.post("/api/maintenance/<int:request_id>/reopen")
@manager_required
def api_reopen(request_id: int):
    body = _j()
    try:
        return _ok(svc.reopen_request(request_id, current_user.id,
                                       body.get("notes", "")))
    except ValueError as e:
        return _err(str(e), 400)


@maintenance_bp.patch("/api/maintenance/<int:request_id>/priority")
@manager_required
def api_update_priority(request_id: int):
    body = _j()
    priority = body.get("priority")
    if not priority:
        return _err("priority is required.", 400)
    try:
        return _ok(svc.update_priority(request_id, priority, current_user.id))
    except ValueError as e:
        return _err(str(e), 400)


@maintenance_bp.get("/api/maintenance/<int:request_id>/history")
@resident_required
def api_history(request_id: int):
    try:
        # Residents: own requests only
        req = svc.get_request(request_id)
        if current_user.role == "resident":
            emp = current_user.employee
            if emp is None or req["employee_id"] != emp.id:
                abort(403)
        return _ok({"history": svc.get_history(request_id)})
    except ValueError as e:
        return _err(str(e), 404)


@maintenance_bp.get("/api/maintenance/overdue")
@manager_required
def api_overdue():
    days = request.args.get("days", 3, type=int)
    return _ok({"requests": svc.overdue_requests(days_open=days)})


# --------------------------------------------------------------------------- #
# Technicians API                                                              #
# --------------------------------------------------------------------------- #

@maintenance_bp.get("/api/technicians")
@manager_required
def api_list_technicians():
    active_only = request.args.get("active_only", "true").lower() != "false"
    return _ok({"technicians": svc.list_technicians(active_only=active_only)})


@maintenance_bp.post("/api/technicians")
@admin_required
def api_create_technician():
    body = _j()
    try:
        tech = svc.create_technician(body)
        log_audit("create", "Technician", tech["id"],
                  f"Technician {tech['full_name']} created.")
        return _ok(tech, 201)
    except ValueError as e:
        return _err(str(e), 409 if "already exists" in str(e) else 400)


@maintenance_bp.get("/api/technicians/<int:tech_id>")
@manager_required
def api_get_technician(tech_id: int):
    try:
        return _ok(svc.get_technician(tech_id))
    except ValueError as e:
        return _err(str(e), 404)


@maintenance_bp.patch("/api/technicians/<int:tech_id>")
@manager_required
def api_update_technician(tech_id: int):
    body = _j()
    try:
        return _ok(svc.update_technician(tech_id, body))
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 400)


# --------------------------------------------------------------------------- #
# AI technician recommendation                                                 #
# --------------------------------------------------------------------------- #

@maintenance_bp.get("/api/maintenance/recommend-technician")
@manager_required
def api_recommend_technician():
    category = request.args.get("category", "other")
    result   = svc.recommend_technician(category)
    return _ok({"technician": result})


# --------------------------------------------------------------------------- #
# HTML pages — Manager                                                         #
# --------------------------------------------------------------------------- #

@maintenance_bp.get("/maintenance")
@manager_required
def maintenance_list():
    page, per_page = _pages()
    buildings, _   = list_buildings(page=1, per_page=100, is_active=True)
    items, meta    = svc.list_requests(
        building_id=request.args.get("building_id", type=int),
        category=request.args.get("category"),
        priority=request.args.get("priority"),
        status=request.args.get("status"),
        page=page, per_page=per_page,
    )
    technicians = svc.list_technicians()
    return render_template(
        "manager/maintenance_list.html",
        requests=items, meta=meta,
        buildings=buildings,
        technicians=technicians,
        filters={
            "building_id": request.args.get("building_id", ""),
            "category":    request.args.get("category", ""),
            "priority":    request.args.get("priority", ""),
            "status":      request.args.get("status", ""),
        },
        CATEGORIES=["electrical", "plumbing", "hvac", "furniture",
                    "appliance", "cleaning", "structural", "other"],
        PRIORITIES=["low", "medium", "high", "urgent"],
        STATUSES=["open", "assigned", "in_progress", "resolved", "closed", "reopened"],
    )


@maintenance_bp.get("/maintenance/<int:request_id>")
@manager_required
def maintenance_detail(request_id: int):
    try:
        req     = svc.get_request(request_id, include_assignments=True)
        history = svc.get_history(request_id)
    except ValueError:
        abort(404)
    technicians = svc.list_technicians()
    return render_template(
        "manager/maintenance_detail.html",
        req=req, history=history, technicians=technicians,
    )


# --------------------------------------------------------------------------- #
# HTML pages — Resident                                                        #
# --------------------------------------------------------------------------- #

@maintenance_bp.get("/resident/maintenance")
@resident_required
def resident_maintenance_list():
    emp  = current_user.employee
    if emp is None:
        return render_template("resident/maintenance_list.html",
                               requests=[], meta={})
    items, meta = svc.list_requests(employee_id=emp.id, per_page=50)
    return render_template("resident/maintenance_list.html",
                           requests=items, meta=meta)


@maintenance_bp.get("/resident/maintenance/new")
@resident_required
def resident_raise_form():
    """Show the raise-request form, pre-populated with resident's room."""
    from datetime import date
    from sqlalchemy import or_
    from app.models.allocation import Allocation
    from app.extensions import db

    emp  = current_user.employee
    room = None
    if emp:
        today = date.today()
        alloc = (
            Allocation.query
            .filter(
                Allocation.employee_id == emp.id,
                Allocation.status.in_(["confirmed", "checked_in"]),
                Allocation.check_in_date <= today,
                or_(
                    Allocation.check_out_date.is_(None),
                    Allocation.check_out_date >= today,
                ),
            )
            .first()
        )
        if alloc and alloc.bed:
            room = alloc.bed.room

    return render_template(
        "resident/maintenance_raise.html",
        room=room,
        CATEGORIES=["electrical", "plumbing", "hvac", "furniture",
                    "appliance", "cleaning", "structural", "other"],
        PRIORITIES=["low", "medium", "high", "urgent"],
    )


# --------------------------------------------------------------------------- #
# QR code routes (Phase 18)                                                   #
# --------------------------------------------------------------------------- #

@maintenance_bp.get("/maintenance/room")
@resident_required
def resident_raise_qr():
    """
    GET /maintenance/room?token=<signed_token>

    QR code scan landing page — validates token, verifies resident is
    authorized for that room, pre-fills the raise form.
    """
    from app.services.qr_service import verify_room_token
    from app.models.building import Room

    token   = request.args.get("token", "")
    room_id = verify_room_token(token)
    if room_id is None:
        return render_template(
            "resident/qr_invalid.html",
            message="This QR code is invalid or has expired."
        ), 400

    room = db.session.get(Room, room_id)
    if room is None:
        return render_template(
            "resident/qr_invalid.html",
            message="Room not found."
        ), 404

    # Verify the resident is allocated to this room
    from datetime import date
    from sqlalchemy import or_
    from app.models.allocation import Allocation

    emp = current_user.employee
    if emp:
        today = date.today()
        alloc = (
            db.session.query(Allocation)
            .join(__import__('app.models.building', fromlist=['Bed']).Bed,
                  __import__('app.models.building', fromlist=['Bed']).Bed.id == Allocation.bed_id)
            .join(Room, Room.id == __import__('app.models.building', fromlist=['Bed']).Bed.room_id)
            .filter(
                Allocation.employee_id == emp.id,
                Room.id == room_id,
                Allocation.status.in_(["confirmed", "checked_in"]),
                Allocation.check_in_date <= today,
                or_(
                    Allocation.check_out_date.is_(None),
                    Allocation.check_out_date >= today,
                ),
            )
            .first()
        )
        if alloc is None and current_user.role == "resident":
            return render_template(
                "resident/qr_invalid.html",
                message="You are not authorized to raise a request for this room."
            ), 403

    return render_template(
        "resident/maintenance_raise.html",
        room=room,
        CATEGORIES=["electrical", "plumbing", "hvac", "furniture",
                    "appliance", "cleaning", "structural", "other"],
        PRIORITIES=["low", "medium", "high", "urgent"],
    )


@maintenance_bp.get("/api/rooms/<int:room_id>/qr.png")
@manager_required
def api_room_qr_png(room_id: int):
    """GET /api/rooms/<id>/qr.png — download PNG QR code."""
    from app.services.qr_service import generate_qr_png_bytes
    from flask import Response
    from app.models.building import Room
    if db.session.get(Room, room_id) is None:
        return _err("Room not found.", 404)
    png = generate_qr_png_bytes(room_id)
    return Response(png, mimetype="image/png",
                    headers={"Content-Disposition":
                             f"attachment; filename=room_{room_id}_qr.png"})


@maintenance_bp.get("/api/rooms/<int:room_id>/qr.svg")
@manager_required
def api_room_qr_svg(room_id: int):
    """GET /api/rooms/<id>/qr.svg — download SVG QR code."""
    from app.services.qr_service import generate_qr_svg_bytes
    from flask import Response
    from app.models.building import Room
    if db.session.get(Room, room_id) is None:
        return _err("Room not found.", 404)
    svg = generate_qr_svg_bytes(room_id)
    return Response(svg, mimetype="image/svg+xml",
                    headers={"Content-Disposition":
                             f"attachment; filename=room_{room_id}_qr.svg"})


@maintenance_bp.get("/maintenance/rooms/qr")
@manager_required
def manager_qr_list():
    """Manager view: list rooms with QR download links."""
    from app.models.building import Room, Floor, Building
    rooms = (
        db.session.query(Room, Floor, Building)
        .join(Floor,    Floor.id    == Room.floor_id)
        .join(Building, Building.id == Floor.building_id)
        .filter(Building.is_active == True, Room.status == "active")  # noqa
        .order_by(Building.building_name, Floor.floor_number, Room.room_number)
        .all()
    )
    return render_template("manager/qr_list.html", rooms=rooms)
