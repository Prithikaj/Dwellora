"""
dwellora — Inventory REST API (Phase 4).

Base prefix: /api/inventory

All endpoints return JSON.
Admin role required for write operations.
Manager role sufficient for read operations.

Hierarchy:
  /buildings                              — Building CRUD
  /buildings/<id>/policies               — BuildingPolicy CRUD
  /buildings/<id>/floors                 — Floor CRUD
  /buildings/<id>/floors/<fid>/rooms     — Room creation (floor-scoped)
  /rooms                                 — Room list (cross-building)
  /rooms/<id>                            — Room GET / PATCH
  /rooms/<id>/amenities                  — configure amenities
  /rooms/<id>/gender                     — configure gender eligibility
  /rooms/<id>/rent                       — configure rent
  /rooms/<id>/beds                       — Bed list + create
  /beds/<id>                             — Bed GET / PATCH
  /summary                               — inventory overview
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request
from flask_login import current_user
from pydantic import ValidationError

from app.services import inventory_service as svc
from utils.auth import (
    admin_required,
    manager_required,
    get_assigned_building_ids,
    ensure_building_access,
    log_audit,
)

inventory_bp = Blueprint("inventory", __name__, url_prefix="/api/inventory")


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

def _ok(data, status: int = 200):
    return jsonify(data), status


def _err(message: str, status: int = 400):
    return jsonify({"error": message}), status


def _parse_body(schema_class):
    """
    Parse request JSON through a Pydantic schema.

    Returns (parsed_dict, None) on success or (None, error_response) on failure.
    """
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
    """Extract page / per_page from query string."""
    page     = request.args.get("page",     1,  type=int)
    per_page = request.args.get("per_page", 20, type=int)
    page     = max(1, page)
    per_page = max(1, min(100, per_page))
    return page, per_page


# =========================================================================== #
# Buildings                                                                    #
# =========================================================================== #

@inventory_bp.get("/buildings")
@manager_required
def list_buildings():
    """
    GET /api/inventory/buildings

    Query params: page, per_page, search, is_active, worksite, gender_policy
    """
    page, per_page = _pagination_args()
    search         = request.args.get("search")
    worksite       = request.args.get("worksite")
    gender_policy  = request.args.get("gender_policy")

    is_active_raw  = request.args.get("is_active")
    is_active      = None
    if is_active_raw is not None:
        is_active = is_active_raw.lower() in ("true", "1", "yes")

    items, meta = svc.list_buildings(
        page=page,
        per_page=per_page,
        search=search,
        is_active=is_active,
        worksite=worksite,
        gender_policy=gender_policy,
        building_ids=get_assigned_building_ids(current_user),
    )
    return _ok({"buildings": items, "meta": meta})


@inventory_bp.get("/buildings/<int:building_id>")
@manager_required
def get_building(building_id: int):
    """GET /api/inventory/buildings/<id>"""
    ensure_building_access(building_id)
    try:
        return _ok(svc.get_building(building_id))
    except ValueError as e:
        return _err(str(e), 404)


@inventory_bp.post("/buildings")
@admin_required
def create_building():
    """POST /api/inventory/buildings"""
    from app.schemas.inventory import BuildingCreate
    data, err = _parse_body(BuildingCreate)
    if err:
        return err
    try:
        building = svc.create_building(data)
        return _ok(building, 201)
    except ValueError as e:
        return _err(str(e), 409)


@inventory_bp.patch("/buildings/<int:building_id>")
@admin_required
def update_building(building_id: int):
    """PATCH /api/inventory/buildings/<id>"""
    from app.schemas.inventory import BuildingUpdate
    data, err = _parse_body(BuildingUpdate)
    if err:
        return err
    # Remove keys that were not supplied at all (None values from optional fields)
    data = {k: v for k, v in data.items() if v is not None}
    try:
        return _ok(svc.update_building(building_id, data))
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 409)


@inventory_bp.post("/buildings/<int:building_id>/deactivate")
@admin_required
def deactivate_building(building_id: int):
    """POST /api/inventory/buildings/<id>/deactivate"""
    try:
        res = svc.deactivate_building(building_id)
        log_audit("update", "Building", building_id, f"Deactivated building {building_id}")
        return _ok(res)
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 409)


@inventory_bp.delete("/buildings/<int:building_id>")
@admin_required
def delete_building(building_id: int):
    """DELETE /api/inventory/buildings/<id> — safeguards buildings with history."""
    try:
        svc.delete_building_safe(building_id)
        log_audit("delete", "Building", building_id, f"Deleted empty building {building_id}")
        return _ok({"deleted": True})
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 409)


@inventory_bp.put("/buildings/<int:building_id>/managers")
@admin_required
def assign_managers(building_id: int):
    """PUT /api/inventory/buildings/<id>/managers — Admin assigns managers."""
    body = request.get_json(silent=True) or {}
    manager_ids = body.get("manager_ids") or []
    try:
        res = svc.assign_building_managers(building_id, manager_ids)
        log_audit("update", "Building", building_id, f"Assigned managers {manager_ids} to building {building_id}")
        return _ok(res)
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 400)


# =========================================================================== #
# Building Policies                                                            #
# =========================================================================== #

@inventory_bp.get("/buildings/<int:building_id>/policies")
@manager_required
def list_policies(building_id: int):
    """GET /api/inventory/buildings/<id>/policies"""
    ensure_building_access(building_id)
    try:
        return _ok({"policies": svc.list_policies(building_id)})
    except ValueError as e:
        return _err(str(e), 404)


@inventory_bp.put("/buildings/<int:building_id>/policies")
@admin_required
def set_policy(building_id: int):
    """
    PUT /api/inventory/buildings/<id>/policies

    Upserts a single policy key. Body: { policy_key, policy_value, description? }
    """
    from app.schemas.inventory import PolicyCreate
    data, err = _parse_body(PolicyCreate)
    if err:
        return err
    try:
        policy = svc.set_policy(
            building_id,
            data["policy_key"],
            data["policy_value"],
            data.get("description"),
        )
        return _ok(policy, 200)
    except ValueError as e:
        return _err(str(e), 404)


@inventory_bp.delete("/buildings/<int:building_id>/policies/<int:policy_id>")
@admin_required
def delete_policy(building_id: int, policy_id: int):
    """DELETE /api/inventory/buildings/<id>/policies/<pid>"""
    try:
        svc.delete_policy(building_id, policy_id)
        return _ok({"message": "Policy deleted."})
    except ValueError as e:
        return _err(str(e), 404)


# =========================================================================== #
# Floors                                                                       #
# =========================================================================== #

@inventory_bp.get("/buildings/<int:building_id>/floors")
@manager_required
def list_floors(building_id: int):
    """GET /api/inventory/buildings/<id>/floors"""
    ensure_building_access(building_id)
    try:
        return _ok({"floors": svc.list_floors(building_id)})
    except ValueError as e:
        return _err(str(e), 404)


@inventory_bp.get("/buildings/<int:building_id>/floors/<int:floor_id>")
@manager_required
def get_floor(building_id: int, floor_id: int):
    """GET /api/inventory/buildings/<id>/floors/<fid>"""
    ensure_building_access(building_id)
    try:
        return _ok(svc.get_floor(building_id, floor_id))
    except ValueError as e:
        return _err(str(e), 404)


@inventory_bp.post("/buildings/<int:building_id>/floors")
@manager_required
def create_floor(building_id: int):
    """POST /api/inventory/buildings/<id>/floors"""
    ensure_building_access(building_id)
    from app.schemas.inventory import FloorCreate
    data, err = _parse_body(FloorCreate)
    if err:
        return err
    try:
        return _ok(svc.create_floor(building_id, data), 201)
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 409)


@inventory_bp.patch("/buildings/<int:building_id>/floors/<int:floor_id>")
@manager_required
def update_floor(building_id: int, floor_id: int):
    """PATCH /api/inventory/buildings/<id>/floors/<fid>"""
    ensure_building_access(building_id)
    from app.schemas.inventory import FloorUpdate
    data, err = _parse_body(FloorUpdate)
    if err:
        return err
    data = {k: v for k, v in data.items() if v is not None}
    try:
        return _ok(svc.update_floor(building_id, floor_id, data))
    except ValueError as e:
        return _err(str(e), 404)


# =========================================================================== #
# Rooms                                                                        #
# =========================================================================== #

@inventory_bp.post("/buildings/<int:building_id>/floors/<int:floor_id>/rooms")
@manager_required
def create_room(building_id: int, floor_id: int):
    """
    POST /api/inventory/buildings/<bid>/floors/<fid>/rooms

    Validates that floor belongs to the stated building.
    """
    ensure_building_access(building_id)
    from app.schemas.inventory import RoomCreate
    # Verify floor belongs to building before creating
    try:
        svc.get_floor(building_id, floor_id)
    except ValueError as e:
        return _err(str(e), 404)

    data, err = _parse_body(RoomCreate)
    if err:
        return err
    try:
        return _ok(svc.create_room(floor_id, data), 201)
    except ValueError as e:
        return _err(str(e), 409 if "already exists" in str(e) else 404)


@inventory_bp.get("/rooms")
@manager_required
def list_rooms():
    """
    GET /api/inventory/rooms

    Query params: building_id, floor_id, page, per_page, search,
                  room_type, status, gender_eligibility
    """
    page, per_page = _pagination_args()
    building_id    = request.args.get("building_id", type=int)
    floor_id       = request.args.get("floor_id", type=int)
    search         = request.args.get("search")
    room_type      = request.args.get("room_type")
    status         = request.args.get("status")
    gender         = request.args.get("gender_eligibility")

    if building_id is not None:
        ensure_building_access(building_id)
    items, meta = svc.list_rooms(
        building_id=building_id,
        floor_id=floor_id,
        page=page,
        per_page=per_page,
        search=search,
        room_type=room_type,
        status=status,
        gender_eligibility=gender,
        building_ids=get_assigned_building_ids(current_user),
    )
    return _ok({"rooms": items, "meta": meta})


@inventory_bp.get("/rooms/<int:room_id>")
@manager_required
def get_room(room_id: int):
    """GET /api/inventory/rooms/<id>"""
    from app.extensions import db
    from app.models.building import Room
    r_obj = db.session.get(Room, room_id)
    if r_obj and r_obj.floor:
        ensure_building_access(r_obj.floor.building_id)
    try:
        return _ok(svc.get_room(room_id))
    except ValueError as e:
        return _err(str(e), 404)


@inventory_bp.patch("/rooms/<int:room_id>")
@manager_required
def update_room(room_id: int):
    """PATCH /api/inventory/rooms/<id>"""
    from app.extensions import db
    from app.models.building import Room
    r_obj = db.session.get(Room, room_id)
    if r_obj and r_obj.floor:
        ensure_building_access(r_obj.floor.building_id)
    from app.schemas.inventory import RoomUpdate
    data, err = _parse_body(RoomUpdate)
    if err:
        return err
    data = {k: v for k, v in data.items() if v is not None}
    try:
        return _ok(svc.update_room(room_id, data))
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 409)


@inventory_bp.put("/rooms/<int:room_id>/amenities")
@admin_required
def configure_amenities(room_id: int):
    """PUT /api/inventory/rooms/<id>/amenities  —  body: { amenities: "..." }"""
    body = request.get_json(silent=True) or {}
    amenities = body.get("amenities", "")
    try:
        return _ok(svc.configure_room_amenities(room_id, amenities))
    except ValueError as e:
        return _err(str(e), 404)


@inventory_bp.put("/rooms/<int:room_id>/gender")
@admin_required
def configure_gender(room_id: int):
    """PUT /api/inventory/rooms/<id>/gender  —  body: { gender_eligibility: "..." }"""
    body = request.get_json(silent=True) or {}
    gender = body.get("gender_eligibility", "mixed")
    try:
        return _ok(svc.configure_room_gender(room_id, gender))
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 422)


@inventory_bp.put("/rooms/<int:room_id>/rent")
@admin_required
def configure_rent(room_id: int):
    """PUT /api/inventory/rooms/<id>/rent  —  body: { monthly_rent: 1500.00 }"""
    body = request.get_json(silent=True) or {}
    try:
        rent = float(body.get("monthly_rent", 0))
    except (TypeError, ValueError):
        return _err("monthly_rent must be a number.", 422)
    try:
        return _ok(svc.configure_room_rent(room_id, rent))
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e) else 422)


# =========================================================================== #
# Beds                                                                         #
# =========================================================================== #

@inventory_bp.get("/rooms/<int:room_id>/beds")
@manager_required
def list_beds(room_id: int):
    """
    GET /api/inventory/rooms/<id>/beds

    Query params: status
    """
    from app.extensions import db
    from app.models.building import Room
    r_obj = db.session.get(Room, room_id)
    if r_obj and r_obj.floor:
        ensure_building_access(r_obj.floor.building_id)
    status = request.args.get("status")
    try:
        beds = svc.list_beds(room_id, status=status)
        return _ok({"beds": beds})
    except ValueError as e:
        return _err(str(e), 404)


@inventory_bp.post("/rooms/<int:room_id>/beds")
@manager_required
def create_bed(room_id: int):
    """POST /api/inventory/rooms/<id>/beds"""
    from app.extensions import db
    from app.models.building import Room
    r_obj = db.session.get(Room, room_id)
    if r_obj and r_obj.floor:
        ensure_building_access(r_obj.floor.building_id)
    from app.schemas.inventory import BedCreate
    data, err = _parse_body(BedCreate)
    if err:
        return err
    try:
        return _ok(svc.create_bed(room_id, data), 201)
    except ValueError as e:
        status_code = 409 if "already exists" in str(e) else (
            400 if "inactive" in str(e) or "capacity" in str(e) else 404
        )
        return _err(str(e), status_code)


@inventory_bp.get("/beds/<int:bed_id>")
@manager_required
def get_bed(bed_id: int):
    """GET /api/inventory/beds/<id>"""
    from app.extensions import db
    from app.models.building import Bed
    b_obj = db.session.get(Bed, bed_id)
    if b_obj and b_obj.room and b_obj.room.floor:
        ensure_building_access(b_obj.room.floor.building_id)
    try:
        return _ok(svc.get_bed(bed_id))
    except ValueError as e:
        return _err(str(e), 404)


@inventory_bp.patch("/beds/<int:bed_id>")
@manager_required
def update_bed(bed_id: int):
    """PATCH /api/inventory/beds/<id>"""
    from app.extensions import db
    from app.models.building import Bed
    b_obj = db.session.get(Bed, bed_id)
    if b_obj and b_obj.room and b_obj.room.floor:
        ensure_building_access(b_obj.room.floor.building_id)
    from app.schemas.inventory import BedUpdate
    data, err = _parse_body(BedUpdate)
    if err:
        return err
    data = {k: v for k, v in data.items() if v is not None}
    try:
        return _ok(svc.update_bed(bed_id, data))
    except ValueError as e:
        status_code = 400 if "inactive" in str(e) else (
            404 if "not found" in str(e) else 409
        )
        return _err(str(e), status_code)


# =========================================================================== #
# Inventory summary / history                                                  #
# =========================================================================== #

@inventory_bp.get("/summary")
@manager_required
def inventory_summary():
    """
    GET /api/inventory/summary

    Query params: building_id (optional)
    """
    building_id = request.args.get("building_id", type=int)
    if building_id is not None:
        ensure_building_access(building_id)
    return _ok(svc.get_inventory_summary(
        building_id=building_id,
        building_ids=get_assigned_building_ids(current_user),
    ))
