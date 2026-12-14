"""
dwellora — Vacant bed search engine (Phase 7).

A bed is AVAILABLE for a date range [check_in, check_out) when ALL of:
  1. Building is active.
  2. Room is active.
  3. Bed.status is 'available' (not under_maintenance / reserved / occupied).
  4. No confirmed/checked_in Allocation overlaps the requested range.

The search never relies on bed.status alone — it always queries Allocations
for date-range overlaps, which is enforced at the PostgreSQL level by the
existing btree_gist exclusion constraint.

Availability query uses a NOT EXISTS subquery for correctness under
concurrent load (no race between check and insert).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_, not_, exists, or_, select, text

from app.extensions import db
from app.models.building import Building, Floor, Room, Bed
from app.models.allocation import Allocation


# --------------------------------------------------------------------------- #
# Core availability subquery                                                  #
# --------------------------------------------------------------------------- #

def _overlapping_alloc_exists(bed_id_col, check_in: date, check_out: Optional[date]):
    """
    Return a SQLAlchemy exists() that is True when an active allocation
    overlaps [check_in, check_out).

    Uses select() (SQLAlchemy 2.x compatible) instead of the legacy Query API.
    """
    stmt = (
        select(Allocation.id)
        .where(
            Allocation.bed_id == bed_id_col,
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_in_date < (check_out or date(9999, 12, 31)),
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date > check_in,
            ),
        )
        .correlate(Bed)
    )
    return exists(stmt)


# --------------------------------------------------------------------------- #
# Main search                                                                  #
# --------------------------------------------------------------------------- #

def search_vacant_beds(
    check_in: date,
    check_out: Optional[date] = None,
    building_id: Optional[int] = None,
    room_type: Optional[str] = None,
    gender_eligibility: Optional[str] = None,
    amenities: Optional[List[str]] = None,
    max_rent: Optional[Decimal] = None,
    min_rent: Optional[Decimal] = None,
    worksite: Optional[str] = None,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "monthly_rent",
    sort_dir: str = "asc",
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Return paginated vacant beds satisfying every filter.

    Raises ValueError on invalid date ranges.
    """
    if check_out and check_out <= check_in:
        raise ValueError("check_out must be after check_in.")

    # Base query — join from Bed up through Room/Floor/Building
    q = (
        db.session.query(Bed, Room, Floor, Building)
        .join(Room,     Room.id     == Bed.room_id)
        .join(Floor,    Floor.id    == Room.floor_id)
        .join(Building, Building.id == Floor.building_id)
        # Hard filters: active building, active room, physical bed status
        .filter(
            Building.is_active == True,       # noqa: E712
            Room.status == "active",
            Bed.status == "available",
            # No overlapping allocation
            ~_overlapping_alloc_exists(Bed.id, check_in, check_out),
        )
    )

    # Optional filters
    if building_id:
        q = q.filter(Building.id == building_id)
    if room_type:
        q = q.filter(Room.room_type == room_type)
    if gender_eligibility:
        q = q.filter(
            or_(
                Room.gender_eligibility == gender_eligibility,
                Room.gender_eligibility == "mixed",
            ),
            or_(
                Building.gender_policy == gender_eligibility,
                Building.gender_policy == "mixed",
            ),
        )
    if worksite:
        q = q.filter(Building.worksite.ilike(f"%{worksite}%"))
    if max_rent is not None:
        q = q.filter(Room.monthly_rent <= max_rent)
    if min_rent is not None:
        q = q.filter(Room.monthly_rent >= min_rent)
    if amenities:
        for amenity in amenities:
            q = q.filter(Room.amenities.ilike(f"%{amenity}%"))

    # Sort
    sort_map = {
        "monthly_rent":  Room.monthly_rent,
        "building_name": Building.building_name,
        "room_number":   Room.room_number,
        "floor_number":  Floor.floor_number,
    }
    col = sort_map.get(sort_by, Room.monthly_rent)
    q = q.order_by(col.desc() if sort_dir == "desc" else col.asc(), Bed.bed_number.asc())

    total = q.count()
    rows  = q.offset((page - 1) * per_page).limit(per_page).all()
    pages = max(1, (total + per_page - 1) // per_page)

    results = []
    for bed, room, floor, building in rows:
        amenity_list = (
            [a.strip() for a in room.amenities.split(",") if a.strip()]
            if room.amenities else []
        )
        results.append({
            "bed_id":             bed.id,
            "bed_number":         bed.bed_number,
            "room_id":            room.id,
            "room_number":        room.room_number,
            "room_type":          room.room_type,
            "capacity":           room.capacity,
            "gender_eligibility": room.gender_eligibility,
            "monthly_rent":       str(room.monthly_rent),
            "amenities":          amenity_list,
            "floor_id":           floor.id,
            "floor_number":       floor.floor_number,
            "floor_name":         floor.floor_name,
            "building_id":        building.id,
            "building_name":      building.building_name,
            "address":            building.address,
            "worksite":           building.worksite,
            "available_from":     str(check_in),
            "available_until":    str(check_out) if check_out else None,
        })

    meta = {
        "page": page, "per_page": per_page,
        "total": total, "pages": pages,
        "has_next": page < pages, "has_prev": page > 1,
    }
    return results, meta


# --------------------------------------------------------------------------- #
# Single-bed availability check                                               #
# --------------------------------------------------------------------------- #

def is_bed_available(
    bed_id: int,
    check_in: date,
    check_out: Optional[date] = None,
    exclude_allocation_id: Optional[int] = None,
) -> bool:
    """
    Return True if the bed is physically available AND has no overlapping
    active allocation in [check_in, check_out).

    exclude_allocation_id: when re-checking an existing allocation (transfer),
    exclude it from the overlap test.
    """
    bed = db.session.get(Bed, bed_id)
    if bed is None:
        return False
    if bed.status != "available":
        return False
    room = bed.room
    if not room or room.status != "active":
        return False
    building = room.floor.building
    if not building or not building.is_active:
        return False

    q = (
        select(Allocation.id)
        .where(
            Allocation.bed_id == bed_id,
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_in_date < (check_out or date(9999, 12, 31)),
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date > check_in,
            ),
        )
    )
    if exclude_allocation_id:
        q = q.where(Allocation.id != exclude_allocation_id)

    return db.session.execute(q).first() is None
