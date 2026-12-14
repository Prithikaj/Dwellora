"""
dwellora — Inventory service (Phase 4).

Business logic for the full Building → Floor → Room → Bed hierarchy.

All validation rules are enforced here before any DB write:
  - No duplicate building names.
  - No duplicate floor numbers within a building.
  - No duplicate room numbers within a floor.
  - No duplicate bed numbers within a room.
  - Bed count must never exceed room capacity.
  - Inactive buildings block bed allocation.
  - Invalid FK relationships are rejected.

Route handlers must NEVER query models directly — call these functions.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, or_

from app.extensions import db
from app.models.building import (
    Building,
    BuildingPolicy,
    Floor,
    Room,
    Bed,
    ManagerBuilding,
)


# =========================================================================== #
# Helpers                                                                      #
# =========================================================================== #

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _serialize_building(b: Building) -> Dict[str, Any]:
    room_count = db.session.query(func.count(Room.id)).join(Floor).filter(Floor.building_id == b.id).scalar() or 0
    bed_count = db.session.query(func.count(Bed.id)).join(Room).join(Floor).filter(Floor.building_id == b.id).scalar() or 0
    managers = [
        {"id": a.user_id, "full_name": a.user.full_name, "email": a.user.email}
        for a in b.manager_assignments.all()
        if a.user
    ]
    return {
        "id":            b.id,
        "building_name": b.building_name,
        "building_code": b.building_code,
        "building_type": b.building_type,
        "total_floors":  b.total_floors,
        "capacity":      b.capacity,
        "amenities":     b.amenities,
        "address":       b.address,
        "worksite":      b.worksite,
        "gender_policy": b.gender_policy,
        "description":   b.description,
        "is_active":     b.is_active,
        "created_at":    b.created_at.isoformat() if b.created_at else None,
        "updated_at":    b.updated_at.isoformat() if b.updated_at else None,
        "floor_count":   b.floors.count(),
        "room_count":    room_count,
        "bed_count":     bed_count,
        "assigned_managers": managers,
    }


def _serialize_policy(p: BuildingPolicy) -> Dict[str, Any]:
    return {
        "id":           p.id,
        "building_id":  p.building_id,
        "policy_key":   p.policy_key,
        "policy_value": p.policy_value,
        "description":  p.description,
    }


def _serialize_floor(f: Floor) -> Dict[str, Any]:
    return {
        "id":           f.id,
        "building_id":  f.building_id,
        "floor_number": f.floor_number,
        "floor_name":   f.floor_name,
        "room_count":   f.rooms.count(),
    }


def _serialize_room(r: Room) -> Dict[str, Any]:
    bed_count = r.beds.count()
    return {
        "id":                 r.id,
        "floor_id":           r.floor_id,
        "room_number":        r.room_number,
        "room_type":          r.room_type,
        "capacity":           r.capacity,
        "amenities":          r.amenities,
        "gender_eligibility": r.gender_eligibility,
        "monthly_rent":       str(r.monthly_rent),
        "status":             r.status,
        "description":        r.description,
        "bed_count":          bed_count,
        "created_at":         r.created_at.isoformat() if r.created_at else None,
        "updated_at":         r.updated_at.isoformat() if r.updated_at else None,
    }


def _serialize_bed(b: Bed) -> Dict[str, Any]:
    return {
        "id":         b.id,
        "room_id":    b.room_id,
        "bed_number": b.bed_number,
        "status":     b.status,
    }


def _paginate(query, page: int, per_page: int) -> Tuple[List, Dict]:
    """Return (items, meta) for a SQLAlchemy query."""
    total   = query.count()
    items   = query.offset((page - 1) * per_page).limit(per_page).all()
    pages   = max(1, (total + per_page - 1) // per_page)
    meta    = {
        "page":       page,
        "per_page":   per_page,
        "total":      total,
        "pages":      pages,
        "has_next":   page < pages,
        "has_prev":   page > 1,
    }
    return items, meta


# =========================================================================== #
# Building CRUD                                                                #
# =========================================================================== #

def list_buildings(
    page: int = 1,
    per_page: int = 20,
    search: Optional[str] = None,
    is_active: Optional[bool] = None,
    worksite: Optional[str] = None,
    gender_policy: Optional[str] = None,
    building_ids: Optional[List[int]] = None,
) -> Tuple[List[Dict], Dict]:
    """Return paginated, filtered list of buildings."""
    q = Building.query.order_by(Building.building_name)
    if building_ids is not None:
        q = q.filter(Building.id.in_(building_ids))

    if search:
        term = f"%{search}%"
        q = q.filter(
            or_(
                Building.building_name.ilike(term),
                Building.address.ilike(term),
                Building.worksite.ilike(term),
            )
        )
    if is_active is not None:
        q = q.filter(Building.is_active == is_active)
    if worksite:
        q = q.filter(Building.worksite.ilike(f"%{worksite}%"))
    if gender_policy:
        q = q.filter(Building.gender_policy == gender_policy)

    items, meta = _paginate(q, page, per_page)
    return [_serialize_building(b) for b in items], meta


def get_building(building_id: int) -> Dict:
    """Return a single building dict or raise ValueError."""
    b = db.session.get(Building, building_id)
    if b is None:
        raise ValueError(f"Building {building_id} not found.")
    return _serialize_building(b)


def create_building(data: Dict) -> Dict:
    """
    Create a building.

    Raises ValueError on duplicate name or invalid data.
    """
    name = data.get("building_name", "").strip()
    if not name:
        raise ValueError("building_name is required.")

    existing = Building.query.filter(
        func.lower(Building.building_name) == name.lower()
    ).first()
    if existing:
        raise ValueError(f"A building named '{name}' already exists.")

    code = (data.get("building_code") or "").strip() or None
    if code and Building.query.filter(func.lower(Building.building_code) == code.lower()).first():
        raise ValueError(f"Building code '{code}' already exists.")

    b = Building(
        building_name = name,
        building_code = code,
        building_type = (data.get("building_type") or "").strip() or None,
        total_floors  = data.get("total_floors"),
        capacity      = data.get("capacity"),
        amenities     = (data.get("amenities") or "").strip() or None,
        address       = data.get("address"),
        worksite      = data.get("worksite"),
        gender_policy = data.get("gender_policy", "mixed"),
        description   = data.get("description"),
        is_active     = data.get("is_active", True),
    )
    db.session.add(b)
    db.session.commit()
    return _serialize_building(b)


def update_building(building_id: int, data: Dict) -> Dict:
    """
    Update allowed fields on a building.

    Raises ValueError if not found or on name collision.
    """
    b = db.session.get(Building, building_id)
    if b is None:
        raise ValueError(f"Building {building_id} not found.")

    if "building_name" in data and data["building_name"] is not None:
        new_name = data["building_name"].strip()
        collision = Building.query.filter(
            func.lower(Building.building_name) == new_name.lower(),
            Building.id != building_id,
        ).first()
        if collision:
            raise ValueError(f"A building named '{new_name}' already exists.")
        b.building_name = new_name

    for field in (
        "building_code", "building_type", "total_floors", "capacity",
        "amenities", "address", "worksite", "gender_policy", "description", "is_active",
    ):
        if field in data and data[field] is not None:
            setattr(b, field, data[field])

    db.session.commit()
    return _serialize_building(b)


def deactivate_building(building_id: int) -> Dict:
    """
    Mark a building inactive.

    Active allocations are NOT automatically cancelled — the caller decides.
    """
    b = db.session.get(Building, building_id)
    if b is None:
        raise ValueError(f"Building {building_id} not found.")
    if not b.is_active:
        raise ValueError(f"Building {building_id} is already inactive.")
    b.is_active = False
    db.session.commit()
    return _serialize_building(b)


def delete_building_safe(building_id: int) -> None:
    """Delete a building ONLY if it has zero floors/allocations/maintenance history."""
    b = db.session.get(Building, building_id)
    if b is None:
        raise ValueError(f"Building {building_id} not found.")
    if b.floors.count() > 0:
        raise ValueError(
            "Cannot permanently delete a building with floors, rooms, or occupancy history. Deactivate it instead."
        )
    db.session.delete(b)
    db.session.commit()


def assign_building_managers(building_id: int, manager_user_ids: List[int]) -> Dict:
    """Replace assigned managers for a building."""
    from app.models.user import User
    b = db.session.get(Building, building_id)
    if b is None:
        raise ValueError(f"Building {building_id} not found.")

    ManagerBuilding.query.filter_by(building_id=building_id).delete()
    for uid in manager_user_ids:
        u = db.session.get(User, int(uid))
        if u and u.role == "manager":
            db.session.add(ManagerBuilding(user_id=u.id, building_id=building_id))
    db.session.commit()
    return _serialize_building(b)


# =========================================================================== #
# BuildingPolicy CRUD                                                          #
# =========================================================================== #

def list_policies(building_id: int) -> List[Dict]:
    """Return all policies for a building."""
    b = db.session.get(Building, building_id)
    if b is None:
        raise ValueError(f"Building {building_id} not found.")
    policies = BuildingPolicy.query.filter_by(building_id=building_id).all()
    return [_serialize_policy(p) for p in policies]


def set_policy(building_id: int, policy_key: str, policy_value: str, description: Optional[str] = None) -> Dict:
    """
    Upsert a policy key on a building.

    Creates the row if it does not exist; updates it if it does.
    """
    b = db.session.get(Building, building_id)
    if b is None:
        raise ValueError(f"Building {building_id} not found.")

    p = BuildingPolicy.query.filter_by(
        building_id=building_id, policy_key=policy_key
    ).first()
    if p is None:
        p = BuildingPolicy(building_id=building_id, policy_key=policy_key)
        db.session.add(p)

    p.policy_value = policy_value
    if description is not None:
        p.description = description

    db.session.commit()
    return _serialize_policy(p)


def delete_policy(building_id: int, policy_id: int) -> None:
    """Delete a policy entry. Raises ValueError if not found."""
    p = BuildingPolicy.query.filter_by(id=policy_id, building_id=building_id).first()
    if p is None:
        raise ValueError(f"Policy {policy_id} not found for building {building_id}.")
    db.session.delete(p)
    db.session.commit()


# =========================================================================== #
# Floor CRUD                                                                   #
# =========================================================================== #

def list_floors(building_id: int) -> List[Dict]:
    """Return all floors for a building."""
    b = db.session.get(Building, building_id)
    if b is None:
        raise ValueError(f"Building {building_id} not found.")
    floors = (
        Floor.query
        .filter_by(building_id=building_id)
        .order_by(Floor.floor_number)
        .all()
    )
    return [_serialize_floor(f) for f in floors]


def get_floor(building_id: int, floor_id: int) -> Dict:
    f = Floor.query.filter_by(id=floor_id, building_id=building_id).first()
    if f is None:
        raise ValueError(f"Floor {floor_id} not found in building {building_id}.")
    return _serialize_floor(f)


def create_floor(building_id: int, data: Dict) -> Dict:
    """
    Add a floor to a building.

    Raises ValueError on:
      - Building not found.
      - Duplicate floor_number within the same building.
    """
    b = db.session.get(Building, building_id)
    if b is None:
        raise ValueError(f"Building {building_id} not found.")

    floor_number = data.get("floor_number")
    if floor_number is None:
        raise ValueError("floor_number is required.")

    duplicate = Floor.query.filter_by(
        building_id=building_id, floor_number=floor_number
    ).first()
    if duplicate:
        raise ValueError(
            f"Floor {floor_number} already exists in building {building_id}."
        )

    f = Floor(
        building_id  = building_id,
        floor_number = floor_number,
        floor_name   = data.get("floor_name"),
    )
    db.session.add(f)
    db.session.commit()
    return _serialize_floor(f)


def update_floor(building_id: int, floor_id: int, data: Dict) -> Dict:
    """Update floor_name (floor_number is immutable after creation)."""
    f = Floor.query.filter_by(id=floor_id, building_id=building_id).first()
    if f is None:
        raise ValueError(f"Floor {floor_id} not found in building {building_id}.")

    if "floor_name" in data:
        f.floor_name = data["floor_name"]

    db.session.commit()
    return _serialize_floor(f)


# =========================================================================== #
# Room CRUD                                                                    #
# =========================================================================== #

def list_rooms(
    building_id: Optional[int] = None,
    floor_id: Optional[int] = None,
    page: int = 1,
    per_page: int = 20,
    search: Optional[str] = None,
    room_type: Optional[str] = None,
    status: Optional[str] = None,
    gender_eligibility: Optional[str] = None,
    building_ids: Optional[List[int]] = None,
) -> Tuple[List[Dict], Dict]:
    """Return paginated, filtered list of rooms."""
    q = Room.query.join(Floor)
    if building_ids is not None:
        q = q.filter(Floor.building_id.in_(building_ids))

    if building_id is not None:
        q = q.filter(Floor.building_id == building_id)
    if floor_id is not None:
        q = q.filter(Room.floor_id == floor_id)
    if search:
        q = q.filter(Room.room_number.ilike(f"%{search}%"))
    if room_type:
        q = q.filter(Room.room_type == room_type)
    if status:
        q = q.filter(Room.status == status)
    if gender_eligibility:
        q = q.filter(Room.gender_eligibility == gender_eligibility)

    q = q.order_by(Floor.floor_number, Room.room_number)

    items, meta = _paginate(q, page, per_page)
    return [_serialize_room(r) for r in items], meta


def get_room(room_id: int) -> Dict:
    r = db.session.get(Room, room_id)
    if r is None:
        raise ValueError(f"Room {room_id} not found.")
    return _serialize_room(r)


def create_room(floor_id: int, data: Dict) -> Dict:
    """
    Add a room to a floor.

    Raises ValueError on:
      - Floor not found.
      - Duplicate room_number within the same floor.
    """
    f = db.session.get(Floor, floor_id)
    if f is None:
        raise ValueError(f"Floor {floor_id} not found.")

    room_number = (data.get("room_number") or "").strip()
    if not room_number:
        raise ValueError("room_number is required.")

    duplicate = Room.query.filter_by(
        floor_id=floor_id, room_number=room_number
    ).first()
    if duplicate:
        raise ValueError(
            f"Room number '{room_number}' already exists on floor {floor_id}."
        )

    r = Room(
        floor_id           = floor_id,
        room_number        = room_number,
        room_type          = data.get("room_type", "single"),
        capacity           = data.get("capacity", 1),
        amenities          = data.get("amenities"),
        gender_eligibility = data.get("gender_eligibility", "mixed"),
        monthly_rent       = data.get("monthly_rent", 0),
        status             = data.get("status", "active"),
        description        = data.get("description"),
    )
    db.session.add(r)
    db.session.commit()
    return _serialize_room(r)


def update_room(room_id: int, data: Dict) -> Dict:
    """
    Update room fields.

    Raises ValueError on:
      - Room not found.
      - Duplicate room_number on the same floor.
      - New capacity < existing bed count.
    """
    r = db.session.get(Room, room_id)
    if r is None:
        raise ValueError(f"Room {room_id} not found.")

    if "room_number" in data and data["room_number"] is not None:
        new_number = data["room_number"].strip()
        collision = Room.query.filter(
            Room.floor_id == r.floor_id,
            Room.room_number == new_number,
            Room.id != room_id,
        ).first()
        if collision:
            raise ValueError(
                f"Room number '{new_number}' already exists on floor {r.floor_id}."
            )
        r.room_number = new_number

    if "capacity" in data and data["capacity"] is not None:
        new_cap = int(data["capacity"])
        bed_count = r.beds.count()
        if new_cap < bed_count:
            raise ValueError(
                f"Cannot reduce capacity to {new_cap}: "
                f"room already has {bed_count} beds."
            )
        r.capacity = new_cap

    for field in (
        "room_type", "amenities", "gender_eligibility",
        "monthly_rent", "status", "description",
    ):
        if field in data and data[field] is not None:
            setattr(r, field, data[field])

    db.session.commit()
    return _serialize_room(r)


def configure_room_amenities(room_id: int, amenities: str) -> Dict:
    """Replace the amenities string for a room."""
    r = db.session.get(Room, room_id)
    if r is None:
        raise ValueError(f"Room {room_id} not found.")
    r.amenities = amenities
    db.session.commit()
    return _serialize_room(r)


def configure_room_gender(room_id: int, gender_eligibility: str) -> Dict:
    """Update gender eligibility for a room."""
    valid = ("male", "female", "mixed")
    if gender_eligibility not in valid:
        raise ValueError(f"gender_eligibility must be one of {valid}")
    r = db.session.get(Room, room_id)
    if r is None:
        raise ValueError(f"Room {room_id} not found.")
    r.gender_eligibility = gender_eligibility
    db.session.commit()
    return _serialize_room(r)


def configure_room_rent(room_id: int, monthly_rent: float) -> Dict:
    """Update monthly rent for a room."""
    if monthly_rent < 0:
        raise ValueError("monthly_rent cannot be negative.")
    r = db.session.get(Room, room_id)
    if r is None:
        raise ValueError(f"Room {room_id} not found.")
    r.monthly_rent = monthly_rent
    db.session.commit()
    return _serialize_room(r)


# =========================================================================== #
# Bed CRUD                                                                     #
# =========================================================================== #

def list_beds(
    room_id: int,
    status: Optional[str] = None,
) -> List[Dict]:
    """Return all beds for a room, optionally filtered by status."""
    r = db.session.get(Room, room_id)
    if r is None:
        raise ValueError(f"Room {room_id} not found.")

    q = Bed.query.filter_by(room_id=room_id)
    if status:
        q = q.filter(Bed.status == status)
    q = q.order_by(Bed.bed_number)
    return [_serialize_bed(b) for b in q.all()]


def get_bed(bed_id: int) -> Dict:
    b = db.session.get(Bed, bed_id)
    if b is None:
        raise ValueError(f"Bed {bed_id} not found.")
    return _serialize_bed(b)


def create_bed(room_id: int, data: Dict) -> Dict:
    """
    Add a bed to a room.

    Raises ValueError on:
      - Room not found.
      - Building inactive.
      - Room capacity would be exceeded.
      - Duplicate bed_number within the same room.
    """
    r = db.session.get(Room, room_id)
    if r is None:
        raise ValueError(f"Room {room_id} not found.")

    # Walk up: Floor → Building and check active status
    building = r.floor.building
    if not building.is_active:
        raise ValueError(
            f"Building '{building.building_name}' is inactive. "
            "Beds cannot be added to inactive buildings."
        )

    # Capacity guard
    current_count = r.beds.count()
    if current_count >= r.capacity:
        raise ValueError(
            f"Room {room_id} is already at full capacity ({r.capacity} beds)."
        )

    bed_number = (data.get("bed_number") or "").strip()
    if not bed_number:
        raise ValueError("bed_number is required.")

    duplicate = Bed.query.filter_by(room_id=room_id, bed_number=bed_number).first()
    if duplicate:
        raise ValueError(
            f"Bed number '{bed_number}' already exists in room {room_id}."
        )

    b = Bed(
        room_id    = room_id,
        bed_number = bed_number,
        status     = data.get("status", "available"),
    )
    db.session.add(b)
    db.session.commit()
    return _serialize_bed(b)


def update_bed(bed_id: int, data: Dict) -> Dict:
    """
    Update bed information.

    Raises ValueError on:
      - Bed not found.
      - Duplicate bed_number within room.
      - Attempting to mark available a bed in an inactive building.
    """
    b = db.session.get(Bed, bed_id)
    if b is None:
        raise ValueError(f"Bed {bed_id} not found.")

    if "bed_number" in data and data["bed_number"] is not None:
        new_number = data["bed_number"].strip()
        collision = Bed.query.filter(
            Bed.room_id == b.room_id,
            Bed.bed_number == new_number,
            Bed.id != bed_id,
        ).first()
        if collision:
            raise ValueError(
                f"Bed number '{new_number}' already exists in room {b.room_id}."
            )
        b.bed_number = new_number

    if "status" in data and data["status"] is not None:
        new_status = data["status"]
        # Prevent allocating beds in inactive buildings
        if new_status in ("available", "reserved", "occupied"):
            building = b.room.floor.building
            if not building.is_active:
                raise ValueError(
                    f"Building '{building.building_name}' is inactive. "
                    "Cannot set bed to an allocatable status."
                )
        b.status = new_status

    db.session.commit()
    return _serialize_bed(b)


# =========================================================================== #
# Inventory history / overview                                                 #
# =========================================================================== #

def get_inventory_summary(
    building_id: Optional[int] = None,
    building_ids: Optional[List[int]] = None,
) -> Dict:
    """
    Return a summary dict of counts across the hierarchy.

    Optionally scoped to a single building or allowed building_ids.
    """
    bq = Building.query
    if building_id is not None:
        bq = bq.filter(Building.id == building_id)
    if building_ids is not None:
        bq = bq.filter(Building.id.in_(building_ids))

    building_ids = [b.id for b in bq.all()]

    floor_q = Floor.query.filter(Floor.building_id.in_(building_ids))
    floor_ids = [f.id for f in floor_q.all()]

    room_q = Room.query.filter(Room.floor_id.in_(floor_ids))
    room_ids = [r.id for r in room_q.all()]

    bed_q = Bed.query.filter(Bed.room_id.in_(room_ids))

    bed_by_status: Dict[str, int] = {}
    for status_val in ("available", "occupied", "under_maintenance", "reserved"):
        bed_by_status[status_val] = Bed.query.filter(
            Bed.room_id.in_(room_ids),
            Bed.status == status_val,
        ).count()

    room_by_status: Dict[str, int] = {}
    for status_val in ("active", "maintenance", "inactive"):
        room_by_status[status_val] = Room.query.filter(
            Room.floor_id.in_(floor_ids),
            Room.status == status_val,
        ).count()

    return {
        "buildings":      len(building_ids),
        "active_buildings": Building.query.filter(
            Building.id.in_(building_ids), Building.is_active == True  # noqa: E712
        ).count(),
        "floors":         len(floor_ids),
        "rooms":          len(room_ids),
        "rooms_by_status": room_by_status,
        "beds":           bed_q.count(),
        "beds_by_status": bed_by_status,
    }
