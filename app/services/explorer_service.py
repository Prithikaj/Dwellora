"""
dwellora — Smart Space Explorer service (Phase 5).

Provides live occupancy data for the 4-screen drill-down:
  Screen 1: Building overview cards
  Screen 2: Floor explorer (per building)
  Screen 3: Room explorer (per floor)
  Screen 4: Bed detail panel (per room)

All numbers are computed from the Allocation table against an optional
date range so the UI can answer "what's available from X to Y?"

Availability logic:
  A bed is considered occupied on a date range [start, end) when there
  exists an active Allocation (confirmed | checked_in) whose date range
  overlaps with the query range.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_, or_, func

from app.extensions import db
from app.models.building import Building, Floor, Room, Bed
from app.models.allocation import Allocation


# --------------------------------------------------------------------------- #
# Internal helpers                                                             #
# --------------------------------------------------------------------------- #

def _occupied_bed_ids(
    bed_ids: List[int],
    check_in: Optional[date],
    check_out: Optional[date],
) -> set:
    """
    Return the set of bed IDs from *bed_ids* that have an active Allocation
    overlapping [check_in, check_out].

    If neither date is given, uses today as check_in with no check_out bound
    (i.e. any active open-ended allocation counts).
    """
    if not bed_ids:
        return set()

    ci = check_in or date.today()

    q = (
        db.session.query(Allocation.bed_id)
        .filter(
            Allocation.bed_id.in_(bed_ids),
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_in_date <= (check_out or date(9999, 12, 31)),
        )
    )
    if check_out:
        q = q.filter(
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= ci,
            )
        )
    else:
        q = q.filter(
            and_(
                Allocation.check_in_date <= ci,
                or_(
                    Allocation.check_out_date.is_(None),
                    Allocation.check_out_date >= ci,
                ),
            )
        )

    return {row[0] for row in q.all()}


def _bed_counts(
    bed_list: List[Bed],
    occupied_ids: set,
) -> Dict[str, int]:
    """Compute status breakdown given a list of Bed objects and occupied id set."""
    total         = len(bed_list)
    maintenance   = sum(1 for b in bed_list if b.status == "under_maintenance")
    reserved      = sum(1 for b in bed_list if b.status == "reserved")
    # Occupied = physically occupied status OR has an active allocation
    occupied      = sum(
        1 for b in bed_list
        if b.status == "occupied" or b.id in occupied_ids
    )
    available     = total - occupied - maintenance - reserved
    available     = max(available, 0)
    return {
        "total":            total,
        "occupied":         occupied,
        "available":        available,
        "reserved":         reserved,
        "under_maintenance": maintenance,
        "occupancy_pct":    round(occupied / total * 100) if total else 0,
    }


# --------------------------------------------------------------------------- #
# Screen 1 — Building overview                                                #
# --------------------------------------------------------------------------- #

def building_overview(
    check_in: Optional[date] = None,
    check_out: Optional[date] = None,
    is_active: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    """
    Return one dict per building with live occupancy stats.
    """
    q = Building.query.order_by(Building.building_name)
    if is_active is not None:
        q = q.filter(Building.is_active == is_active)

    result = []
    for building in q.all():
        # Collect all bed ids for this building in one query
        bed_rows = (
            db.session.query(Bed.id, Bed.status)
            .join(Room, Room.id == Bed.room_id)
            .join(Floor, Floor.id == Room.floor_id)
            .filter(Floor.building_id == building.id)
            .all()
        )
        bed_objects = [type("B", (), {"id": r[0], "status": r[1]})() for r in bed_rows]
        bed_ids     = [r[0] for r in bed_rows]
        occ_ids     = _occupied_bed_ids(bed_ids, check_in, check_out)
        counts      = _bed_counts(bed_objects, occ_ids)

        floor_count = Floor.query.filter_by(building_id=building.id).count()
        room_count  = (
            db.session.query(func.count(Room.id))
            .join(Floor, Floor.id == Room.floor_id)
            .filter(Floor.building_id == building.id)
            .scalar() or 0
        )

        result.append({
            "id":            building.id,
            "building_name": building.building_name,
            "address":       building.address,
            "worksite":      building.worksite,
            "gender_policy": building.gender_policy,
            "is_active":     building.is_active,
            "floor_count":   floor_count,
            "room_count":    room_count,
            **counts,
        })

    return result


# --------------------------------------------------------------------------- #
# Screen 2 — Floor explorer                                                   #
# --------------------------------------------------------------------------- #

def floor_explorer(
    building_id: int,
    check_in: Optional[date] = None,
    check_out: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Return building info + per-floor occupancy stats.
    """
    building = db.session.get(Building, building_id)
    if building is None:
        raise ValueError(f"Building {building_id} not found.")

    floors = (
        Floor.query
        .filter_by(building_id=building_id)
        .order_by(Floor.floor_number)
        .all()
    )

    floors_data = []
    for floor in floors:
        bed_rows = (
            db.session.query(Bed.id, Bed.status)
            .join(Room, Room.id == Bed.room_id)
            .filter(Room.floor_id == floor.id)
            .all()
        )
        bed_objects = [type("B", (), {"id": r[0], "status": r[1]})() for r in bed_rows]
        bed_ids     = [r[0] for r in bed_rows]
        occ_ids     = _occupied_bed_ids(bed_ids, check_in, check_out)
        counts      = _bed_counts(bed_objects, occ_ids)
        room_count  = Room.query.filter_by(floor_id=floor.id).count()

        floors_data.append({
            "id":           floor.id,
            "floor_number": floor.floor_number,
            "floor_name":   floor.floor_name,
            "room_count":   room_count,
            **counts,
        })

    return {
        "building": {
            "id":            building.id,
            "building_name": building.building_name,
            "address":       building.address,
            "worksite":      building.worksite,
            "gender_policy": building.gender_policy,
            "is_active":     building.is_active,
        },
        "floors": floors_data,
    }


# --------------------------------------------------------------------------- #
# Screen 3 — Room explorer                                                    #
# --------------------------------------------------------------------------- #

def room_explorer(
    floor_id: int,
    check_in: Optional[date] = None,
    check_out: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Return floor info + per-room occupancy stats.
    """
    floor = db.session.get(Floor, floor_id)
    if floor is None:
        raise ValueError(f"Floor {floor_id} not found.")

    building = db.session.get(Building, floor.building_id)

    rooms = (
        Room.query
        .filter_by(floor_id=floor_id)
        .order_by(Room.room_number)
        .all()
    )

    rooms_data = []
    for room in rooms:
        beds        = Bed.query.filter_by(room_id=room.id).all()
        bed_ids     = [b.id for b in beds]
        occ_ids     = _occupied_bed_ids(bed_ids, check_in, check_out)
        counts      = _bed_counts(beds, occ_ids)

        amenity_list = (
            [a.strip() for a in room.amenities.split(",") if a.strip()]
            if room.amenities else []
        )

        rooms_data.append({
            "id":                 room.id,
            "room_number":        room.room_number,
            "room_type":          room.room_type,
            "capacity":           room.capacity,
            "amenities":          amenity_list,
            "gender_eligibility": room.gender_eligibility,
            "monthly_rent":       str(room.monthly_rent),
            "status":             room.status,
            "description":        room.description,
            **counts,
        })

    return {
        "building": {
            "id":            building.id,
            "building_name": building.building_name,
        },
        "floor": {
            "id":           floor.id,
            "floor_number": floor.floor_number,
            "floor_name":   floor.floor_name,
        },
        "rooms": rooms_data,
    }


# --------------------------------------------------------------------------- #
# Screen 4 — Bed detail panel                                                 #
# --------------------------------------------------------------------------- #

def bed_detail(
    room_id: int,
    check_in: Optional[date] = None,
    check_out: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Return room info + individual bed statuses.

    Each bed gets a computed 'is_available' field based on the query range.
    """
    room = db.session.get(Room, room_id)
    if room is None:
        raise ValueError(f"Room {room_id} not found.")

    floor    = db.session.get(Floor, room.floor_id)
    building = db.session.get(Building, floor.building_id)

    beds    = Bed.query.filter_by(room_id=room_id).order_by(Bed.bed_number).all()
    bed_ids = [b.id for b in beds]
    occ_ids = _occupied_bed_ids(bed_ids, check_in, check_out)

    beds_data = []
    for bed in beds:
        alloc = None
        if bed.id in occ_ids:
            # Fetch current allocation details for display
            alloc_obj = (
                Allocation.query
                .filter(
                    Allocation.bed_id == bed.id,
                    Allocation.status.in_(["confirmed", "checked_in"]),
                )
                .order_by(Allocation.check_in_date.desc())
                .first()
            )
            if alloc_obj:
                alloc = {
                    "id":             alloc_obj.id,
                    "status":         alloc_obj.status,
                    "check_in_date":  str(alloc_obj.check_in_date),
                    "check_out_date": str(alloc_obj.check_out_date) if alloc_obj.check_out_date else None,
                }

        beds_data.append({
            "id":           bed.id,
            "bed_number":   bed.bed_number,
            "status":       bed.status,
            "is_available": bed.id not in occ_ids and bed.status == "available",
            "allocation":   alloc,
        })

    amenity_list = (
        [a.strip() for a in room.amenities.split(",") if a.strip()]
        if room.amenities else []
    )

    return {
        "building": {
            "id":            building.id,
            "building_name": building.building_name,
            "is_active":     building.is_active,
        },
        "floor": {
            "id":           floor.id,
            "floor_number": floor.floor_number,
            "floor_name":   floor.floor_name,
        },
        "room": {
            "id":                 room.id,
            "room_number":        room.room_number,
            "room_type":          room.room_type,
            "capacity":           room.capacity,
            "amenities":          amenity_list,
            "gender_eligibility": room.gender_eligibility,
            "monthly_rent":       str(room.monthly_rent),
            "status":             room.status,
            "description":        room.description,
        },
        "beds": beds_data,
        "summary": _bed_counts(beds, occ_ids),
    }
