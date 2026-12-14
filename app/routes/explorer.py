"""
dwellora — Smart Space Explorer routes (Phase 5).

HTML page:   GET  /explorer
API data:
  GET /api/explorer/buildings          — Screen 1 building cards
  GET /api/explorer/buildings/<id>     — Screen 2 floor explorer
  GET /api/explorer/floors/<id>        — Screen 3 room explorer
  GET /api/explorer/rooms/<id>         — Screen 4 bed detail panel

All API endpoints accept optional query params:
  check_in=YYYY-MM-DD  check_out=YYYY-MM-DD

Access: manager_required (admin or manager role).
"""

from __future__ import annotations

from datetime import date

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user

from app.extensions import db
from app.models.building import Floor, Room
from app.services import explorer_service as svc
from utils.auth import manager_required, get_assigned_building_ids, ensure_building_access

explorer_bp = Blueprint("explorer", __name__)


# --------------------------------------------------------------------------- #
# Helpers                                                                     #
# --------------------------------------------------------------------------- #

def _ok(data, status: int = 200):
    return jsonify(data), status


def _err(message: str, status: int = 400):
    return jsonify({"error": message}), status


def _date_param(name: str) -> date | None:
    raw = request.args.get(name)
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# HTML page                                                                    #
# --------------------------------------------------------------------------- #

@explorer_bp.get("/explorer")
@manager_required
def explorer_page():
    """Render the Smart Space Explorer SPA shell."""
    return render_template("manager/explorer.html")


# --------------------------------------------------------------------------- #
# API — Screen 1: buildings                                                   #
# --------------------------------------------------------------------------- #

@explorer_bp.get("/api/explorer/buildings")
@manager_required
def api_buildings():
    """
    GET /api/explorer/buildings

    Query params: check_in, check_out, is_active
    """
    check_in  = _date_param("check_in")
    check_out = _date_param("check_out")

    is_active_raw = request.args.get("is_active")
    is_active = None
    if is_active_raw is not None:
        is_active = is_active_raw.lower() in ("true", "1", "yes")

    buildings = svc.building_overview(
        check_in=check_in,
        check_out=check_out,
        is_active=is_active,
    )
    allowed = get_assigned_building_ids(current_user)
    if allowed is not None:
        buildings = [b for b in buildings if b["id"] in allowed]
    return _ok({"buildings": buildings})


# --------------------------------------------------------------------------- #
# API — Screen 2: floors in a building                                        #
# --------------------------------------------------------------------------- #

@explorer_bp.get("/api/explorer/buildings/<int:building_id>")
@manager_required
def api_floors(building_id: int):
    """
    GET /api/explorer/buildings/<id>

    Query params: check_in, check_out
    """
    ensure_building_access(building_id)
    check_in  = _date_param("check_in")
    check_out = _date_param("check_out")
    try:
        data = svc.floor_explorer(building_id, check_in=check_in, check_out=check_out)
        return _ok(data)
    except ValueError as e:
        return _err(str(e), 404)


# --------------------------------------------------------------------------- #
# API — Screen 3: rooms on a floor                                            #
# --------------------------------------------------------------------------- #

@explorer_bp.get("/api/explorer/floors/<int:floor_id>")
@manager_required
def api_rooms(floor_id: int):
    """
    GET /api/explorer/floors/<id>

    Query params: check_in, check_out
    """
    fl = db.session.get(Floor, floor_id)
    if fl:
        ensure_building_access(fl.building_id)
    check_in  = _date_param("check_in")
    check_out = _date_param("check_out")
    try:
        data = svc.room_explorer(floor_id, check_in=check_in, check_out=check_out)
        return _ok(data)
    except ValueError as e:
        return _err(str(e), 404)


# --------------------------------------------------------------------------- #
# API — Screen 4: beds in a room                                              #
# --------------------------------------------------------------------------- #

@explorer_bp.get("/api/explorer/rooms/<int:room_id>")
@manager_required
def api_beds(room_id: int):
    """
    GET /api/explorer/rooms/<id>

    Query params: check_in, check_out
    """
    rm = db.session.get(Room, room_id)
    if rm and rm.floor:
        ensure_building_access(rm.floor.building_id)
    check_in  = _date_param("check_in")
    check_out = _date_param("check_out")
    try:
        data = svc.bed_detail(room_id, check_in=check_in, check_out=check_out)
        return _ok(data)
    except ValueError as e:
        return _err(str(e), 404)
