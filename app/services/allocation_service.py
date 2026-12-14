"""
dwellora — Allocation service (Phases 8, 9, 10).

Covers the complete lifecycle:
  Phase 8:  Manager allocates / transfers / checks in / checks out.
  Phase 9:  Resident submits a request; manager approves / rejects.
  Phase 10: Inventory handover at check-in and check-out.

CRITICAL RULES (all enforced here before DB write):
  - One active allocation per employee at a time.
  - No date-overlap on the same bed (backed by pg gist constraint).
  - No allocation in inactive building or maintenance room.
  - No allocation on bed whose physical status is not 'available'.
  - checkout >= check_in.
  - Transfer: cancel old allocation, create new one atomically.
  - Approval: re-validate everything — bed may have become unavailable.
  - Every state change writes AllocationHistory.
  - Bed.status updated: available→occupied on check-in, occupied→available
    on checkout / cancellation.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.allocation import Allocation, AllocationRequest, AllocationHistory
from app.models.building import Bed, Room, Floor, Building
from app.models.employee import Employee
from app.models.inventory import InventoryHandover
from app.services.search_service import is_bed_available


# --------------------------------------------------------------------------- #
# Serializers                                                                  #
# --------------------------------------------------------------------------- #

def _ser_alloc(a: Allocation) -> Dict[str, Any]:
    bed   = a.bed
    room  = bed.room   if bed  else None
    floor = room.floor if room else None
    bldg  = floor.building if floor else None
    emp   = a.employee
    return {
        "id":               a.id,
        "employee_id":      a.employee_id,
        "employee_name":    emp.full_name     if emp  else None,
        "employee_code":    emp.employee_code if emp  else None,
        "bed_id":           a.bed_id,
        "bed_number":       bed.bed_number    if bed  else None,
        "room_id":          room.id           if room else None,
        "room_number":      room.room_number  if room else None,
        "room_type":        room.room_type    if room else None,
        "floor_id":         floor.id          if floor else None,
        "floor_number":     floor.floor_number if floor else None,
        "floor_name":       floor.floor_name   if floor else None,
        "building_id":      bldg.id            if bldg  else None,
        "building_name":    bldg.building_name if bldg  else None,
        "check_in_date":    str(a.check_in_date),
        "check_out_date":   str(a.check_out_date) if a.check_out_date else None,
        "actual_check_in":  a.actual_check_in.isoformat()  if a.actual_check_in  else None,
        "actual_check_out": a.actual_check_out.isoformat() if a.actual_check_out else None,
        "status":           a.status,
        "approved_by":      a.approved_by,
        "created_at":       a.created_at.isoformat() if a.created_at else None,
    }


def _ser_request(r: AllocationRequest) -> Dict[str, Any]:
    emp  = r.employee
    bldg = r.preferred_building
    bed  = r.requested_bed
    bed_room = bed.room if bed else None
    bed_floor = bed_room.floor if bed_room else None
    bed_bldg = bed_floor.building if bed_floor else None
    return {
        "id":                        r.id,
        "employee_id":               r.employee_id,
        "employee_name":             emp.full_name     if emp  else None,
        "employee_code":             emp.employee_code if emp  else None,
        "department":                emp.department    if emp  else None,
        "preferred_building_id":     r.preferred_building_id or (bed_bldg.id if bed_bldg else None),
        "preferred_building":        bldg.building_name if bldg else (bed_bldg.building_name if bed_bldg else None),
        "requested_room_type":       r.requested_room_type or (bed_room.room_type if bed_room else None),
        "requested_check_in":        str(r.requested_check_in)  if r.requested_check_in  else None,
        "requested_check_out":       str(r.requested_check_out) if r.requested_check_out else None,
        "preferences":               r.preferences,
        "requested_bed_id":          r.requested_bed_id,
        "requested_bed":             bed.bed_number if bed else None,
        "requested_bed_room":        bed_room.room_number if bed_room else None,
        "requested_bed_building":    bed_bldg.building_name if bed_bldg else None,
        "requested_bed_building_id": bed_bldg.id if bed_bldg else None,
        "requested_bed_room_type":   bed_room.room_type if bed_room else None,
        "status":                    r.status,
        "rejection_reason":          r.rejection_reason,
        "reviewed_at":               r.reviewed_at.isoformat() if r.reviewed_at else None,
        "created_at":                r.created_at.isoformat()  if r.created_at  else None,
    }


def _ser_handover(h: InventoryHandover) -> Dict[str, Any]:
    return {
        "id":                   h.id,
        "allocation_id":        h.allocation_id,
        "item_name":            h.item_name,
        "quantity":             h.quantity,
        "condition_at_handover": h.condition_at_handover,
        "handover_date":        str(h.handover_date)  if h.handover_date  else None,
        "condition_at_return":  h.condition_at_return,
        "return_date":          str(h.return_date)    if h.return_date    else None,
        "resident_acknowledged": h.resident_acknowledged,
        "handover_notes":       h.handover_notes,
        "return_notes":         h.return_notes,
    }


def _paginate(query, page: int, per_page: int) -> Tuple[List, Dict]:
    total = query.count()
    items = query.offset((page - 1) * per_page).limit(per_page).all()
    pages = max(1, (total + per_page - 1) // per_page)
    return items, {"page": page, "per_page": per_page, "total": total,
                   "pages": pages, "has_next": page < pages, "has_prev": page > 1}


def _write_history(alloc: Allocation, old_status: Optional[str],
                   new_status: str, actor_id: Optional[int], notes: str = "") -> None:
    db.session.add(AllocationHistory(
        allocation_id=alloc.id,
        employee_id=alloc.employee_id,
        bed_id=alloc.bed_id,
        old_status=old_status,
        new_status=new_status,
        changed_by_id=actor_id,
        notes=notes,
    ))


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# Guards                                                                      #
# --------------------------------------------------------------------------- #

def _guard_bed(bed_id: int, check_in: date,
               check_out: Optional[date],
               exclude_alloc_id: Optional[int] = None,
               employee: Optional[Employee] = None) -> Bed:
    """Validate bed exists, matches policies, and is available. Returns Bed."""
    bed = db.session.get(Bed, bed_id)
    if bed is None:
        raise ValueError(f"Bed {bed_id} not found.")

    room = bed.room
    if not room:
        raise ValueError("Bed has no associated room.")
    if room.status != "active":
        raise ValueError(f"Room {room.room_number} is not active (status: {room.status}).")

    bldg = room.floor.building
    if not bldg.is_active:
        raise ValueError(f"Building '{bldg.building_name}' is inactive.")

    if employee is not None:
        if bldg.gender_policy not in ("mixed", employee.gender):
            raise ValueError(
                f"Building '{bldg.building_name}' gender policy is '{bldg.gender_policy}'; "
                f"cannot allocate '{employee.gender}' employee."
            )
        if room.gender_eligibility not in ("mixed", employee.gender):
            raise ValueError(
                f"Room {room.room_number} is restricted to '{room.gender_eligibility}' residents; "
                f"cannot allocate '{employee.gender}' employee."
            )

    if bed.status == "under_maintenance":
        raise ValueError(f"Bed {bed.bed_number} is under maintenance.")
    if bed.status == "reserved":
        raise ValueError(f"Bed {bed.bed_number} is reserved.")
    if bed.status == "occupied":
        raise ValueError(f"Bed {bed.bed_number} is already occupied.")

    if not is_bed_available(bed_id, check_in, check_out, exclude_alloc_id):
        raise ValueError(
            f"Bed {bed.bed_number} is not available for "
            f"{check_in} → {check_out or 'open-ended'}."
        )
    return bed


def _guard_one_active(
    employee_id: int,
    check_in: Optional[date] = None,
    check_out: Optional[date] = None,
) -> None:
    """
    Raise if employee already has an overlapping confirmed/checked_in allocation.

    Uses half-open interval [check_in, check_out) so consecutive non-overlapping
    stays (e.g. ending on Dec 20 and starting on Dec 20 or Dec 21) are allowed.
    """
    today = date.today()
    q = Allocation.query.filter(
        Allocation.employee_id == employee_id,
        Allocation.status.in_(["confirmed", "checked_in"]),
    )
    if check_in is not None:
        q = q.filter(
            Allocation.check_in_date < (check_out or date(9999, 12, 31)),
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date > check_in,
            ),
        )
    else:
        q = q.filter(
            Allocation.check_in_date <= date(9999, 12, 31),
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= today,
            ),
        )
    existing = q.first()
    if existing:
        raise ValueError(
            f"Employee {employee_id} already has an active overlapping allocation "
            f"(ID {existing.id}: {existing.check_in_date} to {existing.check_out_date or 'open-ended'})."
        )


# --------------------------------------------------------------------------- #
# Phase 8 — Manager allocation                                                #
# --------------------------------------------------------------------------- #

def create_allocation(
    employee_id: int,
    bed_id: int,
    check_in_date: date,
    check_out_date: Optional[date],
    actor_id: int,
) -> Dict:
    """
    Manager directly allocates an employee to a bed.

    Raises ValueError on any business-rule violation.
    """
    emp = db.session.get(Employee, employee_id)
    if emp is None:
        raise ValueError(f"Employee {employee_id} not found.")
    if check_out_date and check_out_date <= check_in_date:
        raise ValueError("check_out_date must be after check_in_date.")

    _guard_one_active(employee_id, check_in_date, check_out_date)
    _guard_bed(bed_id, check_in_date, check_out_date, employee=emp)

    alloc = Allocation(
        employee_id=employee_id,
        bed_id=bed_id,
        check_in_date=check_in_date,
        check_out_date=check_out_date,
        status="confirmed",
        approved_by=actor_id,
    )
    db.session.add(alloc)
    db.session.flush()
    _write_history(alloc, None, "confirmed", actor_id, "Direct allocation by manager.")
    db.session.commit()

    # Fire notification
    try:
        from app.services.notification_service import on_allocation_created
        bed   = db.session.get(Bed, bed_id)
        room  = bed.room if bed else None
        bldg  = room.floor.building if room else None
        on_allocation_created(
            employee_id, alloc.id,
            bldg.building_name if bldg else "—",
            room.room_number   if room else "—",
        )
    except Exception:
        pass

    return _ser_alloc(alloc)


def list_allocations(
    employee_id: Optional[int] = None,
    status: Optional[str] = None,
    building_id: Optional[int] = None,
    page: int = 1,
    per_page: int = 20,
) -> Tuple[List[Dict], Dict]:
    q = Allocation.query.order_by(Allocation.check_in_date.desc())
    if employee_id:
        q = q.filter(Allocation.employee_id == employee_id)
    if status:
        q = q.filter(Allocation.status == status)
    if building_id:
        q = (
            q.join(Bed,      Bed.id      == Allocation.bed_id)
             .join(Room,     Room.id     == Bed.room_id)
             .join(Floor,    Floor.id    == Room.floor_id)
             .join(Building, Building.id == Floor.building_id)
             .filter(Building.id == building_id)
        )
    items, meta = _paginate(q, page, per_page)
    return [_ser_alloc(a) for a in items], meta


def get_allocation(allocation_id: int) -> Dict:
    a = db.session.get(Allocation, allocation_id)
    if a is None:
        raise ValueError(f"Allocation {allocation_id} not found.")
    return _ser_alloc(a)


def cancel_allocation(allocation_id: int, actor_id: int, reason: str = "") -> Dict:
    """Cancel a confirmed or checked_in allocation."""
    a = db.session.get(Allocation, allocation_id)
    if a is None:
        raise ValueError(f"Allocation {allocation_id} not found.")
    if a.status not in ("confirmed", "checked_in"):
        raise ValueError(f"Cannot cancel allocation in status '{a.status}'.")

    old = a.status
    a.status = "cancelled"
    # Return bed to available
    bed = a.bed
    if bed and bed.status == "occupied":
        bed.status = "available"

    _write_history(a, old, "cancelled", actor_id, reason or "Cancelled by manager.")
    db.session.commit()
    return _ser_alloc(a)


def transfer_resident(
    allocation_id: int,
    new_bed_id: int,
    transfer_date: date,
    new_check_out: Optional[date],
    actor_id: int,
    reason: str = "",
) -> Dict:
    """
    Transfer resident to a new bed on transfer_date.

    Atomically:
      1. Cancel old allocation (retroactively set check_out = transfer_date).
      2. Create new allocation starting on transfer_date.
    """
    old_alloc = db.session.get(Allocation, allocation_id)
    if old_alloc is None:
        raise ValueError(f"Allocation {allocation_id} not found.")
    if old_alloc.status not in ("confirmed", "checked_in"):
        raise ValueError(f"Cannot transfer allocation in status '{old_alloc.status}'.")
    if new_check_out and new_check_out <= transfer_date:
        raise ValueError("new_check_out must be after transfer_date.")

    _guard_bed(new_bed_id, transfer_date, new_check_out, employee=old_alloc.employee)

    # Close old allocation at transfer_date
    old_status = old_alloc.status
    old_alloc.check_out_date = transfer_date
    old_alloc.actual_check_out = _now()
    old_alloc.status = "checked_out"
    old_bed = old_alloc.bed
    if old_bed and old_bed.status == "occupied":
        old_bed.status = "available"
    _write_history(old_alloc, old_status, "checked_out", actor_id,
                   f"Transfer out: {reason}")

    # Create new allocation (remain checked_in if resident is already checked in and transfer is effective today)
    immediate = (old_status == "checked_in" and transfer_date <= date.today())
    new_status = "checked_in" if immediate else "confirmed"
    new_alloc = Allocation(
        employee_id=old_alloc.employee_id,
        bed_id=new_bed_id,
        check_in_date=transfer_date,
        check_out_date=new_check_out,
        status=new_status,
        actual_check_in=_now() if immediate else None,
        approved_by=actor_id,
    )
    if immediate:
        new_bed = db.session.get(Bed, new_bed_id)
        if new_bed:
            new_bed.status = "occupied"
    db.session.add(new_alloc)
    db.session.flush()
    _write_history(new_alloc, None, new_status, actor_id,
                   f"Transfer in from allocation {allocation_id}: {reason}")
    db.session.commit()
    return _ser_alloc(new_alloc)


# --------------------------------------------------------------------------- #
# Phase 10 — Check-in / Check-out                                             #
# --------------------------------------------------------------------------- #

def confirm_checkin(
    allocation_id: int,
    actor_id: int,
    actual_date: Optional[datetime] = None,
) -> Dict:
    a = db.session.get(Allocation, allocation_id)
    if a is None:
        raise ValueError(f"Allocation {allocation_id} not found.")
    if a.status != "confirmed":
        raise ValueError(f"Cannot check-in allocation with status '{a.status}'.")

    bed = a.bed
    if bed:
        if bed.room and bed.room.status != "active":
            raise ValueError(
                f"Room {bed.room.room_number} is not active (status: {bed.room.status})."
            )
        if bed.status == "under_maintenance":
            raise ValueError(f"Bed {bed.bed_number} is under maintenance.")
        bed.status = "occupied"

    a.status = "checked_in"
    a.actual_check_in = actual_date or _now()

    _write_history(a, "confirmed", "checked_in", actor_id, "Resident checked in.")
    db.session.commit()

    try:
        from app.services.notification_service import on_checkin_completed
        on_checkin_completed(a.employee_id, a.id)
    except Exception:
        pass

    return _ser_alloc(a)


def confirm_checkout(
    allocation_id: int,
    actor_id: int,
    actual_date: Optional[datetime] = None,
) -> Dict:
    a = db.session.get(Allocation, allocation_id)
    if a is None:
        raise ValueError(f"Allocation {allocation_id} not found.")
    if a.status != "checked_in":
        raise ValueError(f"Cannot check-out allocation with status '{a.status}'.")

    checkout_dt = actual_date or _now()
    if a.actual_check_in and checkout_dt < a.actual_check_in:
        raise ValueError("checkout datetime cannot be before actual check-in datetime.")

    a.status = "checked_out"
    a.actual_check_out = checkout_dt
    a.check_out_date = checkout_dt.date()

    bed = a.bed
    if bed:
        bed.status = "available"

    _write_history(a, "checked_in", "checked_out", actor_id, "Resident checked out.")
    db.session.commit()
    return _ser_alloc(a)


# --------------------------------------------------------------------------- #
# Phase 9 — Resident allocation requests                                      #
# --------------------------------------------------------------------------- #

def submit_request(
    employee_id: int,
    preferred_building_id: Optional[int],
    requested_room_type: Optional[str],
    requested_check_in: Optional[date],
    requested_check_out: Optional[date],
    preferences: Optional[str],
    requested_bed_id: Optional[int],
) -> Dict:
    """Resident submits an accommodation request."""
    emp = db.session.get(Employee, employee_id)
    if emp is None:
        raise ValueError(f"Employee {employee_id} not found.")

    if requested_check_in and requested_check_out:
        if requested_check_out <= requested_check_in:
            raise ValueError("requested_check_out must be after requested_check_in.")

    if requested_check_in:
        _guard_one_active(employee_id, requested_check_in, requested_check_out)

    # Resident may only have one pending request at a time
    existing = AllocationRequest.query.filter_by(
        employee_id=employee_id, status="pending"
    ).first()
    if existing:
        raise ValueError(
            f"Employee {employee_id} already has a pending request (ID {existing.id})."
        )

    if requested_bed_id:
        bed = db.session.get(Bed, requested_bed_id)
        if bed is None:
            raise ValueError(f"Requested bed {requested_bed_id} not found.")
        ci_check = requested_check_in or date.today()
        _guard_bed(bed.id, ci_check, requested_check_out, employee=emp)
        if not preferred_building_id and bed.room and bed.room.floor:
            preferred_building_id = bed.room.floor.building_id
        if not requested_room_type and bed.room:
            requested_room_type = bed.room.room_type

    req = AllocationRequest(
        employee_id=employee_id,
        preferred_building_id=preferred_building_id,
        requested_room_type=requested_room_type,
        requested_check_in=requested_check_in,
        requested_check_out=requested_check_out,
        preferences=preferences,
        requested_bed_id=requested_bed_id,
        status="pending",
    )
    db.session.add(req)
    db.session.commit()

    try:
        from app.services.notification_service import on_allocation_request_submitted
        on_allocation_request_submitted(employee_id, req.id)
    except Exception:
        pass

    return _ser_request(req)


def cancel_request(request_id: int, actor_employee_id: int) -> Dict:
    """Resident (or manager) cancels a pending request."""
    req = db.session.get(AllocationRequest, request_id)
    if req is None:
        raise ValueError(f"Request {request_id} not found.")
    if req.status != "pending":
        raise ValueError(f"Cannot cancel request in status '{req.status}'.")
    # Only the owning employee or a manager may cancel
    if req.employee_id != actor_employee_id:
        raise ValueError("You can only cancel your own request.")
    req.status = "cancelled"
    db.session.commit()
    return _ser_request(req)


def approve_request(
    request_id: int,
    manager_id: int,
    bed_id: int,
    check_in_date: date,
    check_out_date: Optional[date],
) -> Dict:
    """
    Manager approves a request.

    Re-validates everything — bed may have become unavailable since submission.
    Creates an Allocation inside the same transaction.
    """
    req = db.session.get(AllocationRequest, request_id)
    if req is None:
        raise ValueError(f"Request {request_id} not found.")
    if req.status != "pending":
        raise ValueError(f"Request is already '{req.status}'.")
    if check_out_date and check_out_date <= check_in_date:
        raise ValueError("check_out_date must be after check_in_date.")

    # Re-validate employee
    emp = db.session.get(Employee, req.employee_id)
    if emp is None:
        raise ValueError("Employee record not found.")

    # Re-validate bed availability & employee date overlap
    _guard_one_active(req.employee_id, check_in_date, check_out_date)
    _guard_bed(bed_id, check_in_date, check_out_date, employee=emp)

    # Mark request approved
    req.status = "approved"
    req.manager_id = manager_id
    req.reviewed_at = _now()

    # Create allocation
    alloc = Allocation(
        employee_id=req.employee_id,
        bed_id=bed_id,
        check_in_date=check_in_date,
        check_out_date=check_out_date,
        status="confirmed",
        approved_by=manager_id,
    )
    db.session.add(alloc)
    db.session.flush()
    _write_history(alloc, None, "confirmed", manager_id,
                   f"Approved from request {request_id}.")

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ValueError(
            "Allocation failed due to a concurrent booking on this bed. "
            "Please search for another available bed."
        )

    return {"request": _ser_request(req), "allocation": _ser_alloc(alloc)}


def reject_request(
    request_id: int,
    manager_id: int,
    reason: str,
) -> Dict:
    if not reason or len(reason.strip()) < 5:
        raise ValueError("rejection_reason must be at least 5 characters.")
    req = db.session.get(AllocationRequest, request_id)
    if req is None:
        raise ValueError(f"Request {request_id} not found.")
    if req.status != "pending":
        raise ValueError(f"Request is already '{req.status}'.")
    req.status = "rejected"
    req.rejection_reason = reason.strip()
    req.manager_id = manager_id
    req.reviewed_at = _now()
    db.session.commit()
    return _ser_request(req)


def list_requests(
    employee_id: Optional[int] = None,
    status: Optional[str] = None,
    page: int = 1,
    per_page: int = 20,
) -> Tuple[List[Dict], Dict]:
    q = AllocationRequest.query.order_by(AllocationRequest.created_at.desc())
    if employee_id:
        q = q.filter(AllocationRequest.employee_id == employee_id)
    if status:
        q = q.filter(AllocationRequest.status == status)
    items, meta = _paginate(q, page, per_page)
    return [_ser_request(r) for r in items], meta


def get_request(request_id: int) -> Dict:
    r = db.session.get(AllocationRequest, request_id)
    if r is None:
        raise ValueError(f"Request {request_id} not found.")
    return _ser_request(r)


# --------------------------------------------------------------------------- #
# Phase 10 — Inventory handover                                               #
# --------------------------------------------------------------------------- #

def add_handover_item(
    allocation_id: int,
    item_name: str,
    quantity: int,
    condition: str,
    handover_date: date,
    notes: Optional[str],
    employee_id: Optional[int],
    acknowledged: bool = False,
) -> Dict:
    a = db.session.get(Allocation, allocation_id)
    if a is None:
        raise ValueError(f"Allocation {allocation_id} not found.")
    if a.status not in ("confirmed", "checked_in"):
        raise ValueError("Can only record handover for confirmed/checked_in allocations.")
    valid_conditions = ("good", "fair", "damaged", "missing")
    if condition not in valid_conditions:
        raise ValueError(f"condition must be one of {valid_conditions}.")
    if quantity < 1:
        raise ValueError("quantity must be at least 1.")

    h = InventoryHandover(
        allocation_id=allocation_id,
        employee_id=employee_id if employee_id is not None else a.employee_id,
        item_name=item_name.strip(),
        quantity=quantity,
        condition_at_handover=condition,
        handover_date=handover_date,
        handover_notes=notes,
        resident_acknowledged=acknowledged,
    )
    db.session.add(h)
    db.session.commit()
    return _ser_handover(h)


def record_return(
    handover_id: int,
    condition_at_return: str,
    return_date: date,
    return_notes: Optional[str],
) -> Dict:
    h = db.session.get(InventoryHandover, handover_id)
    if h is None:
        raise ValueError(f"Handover item {handover_id} not found.")
    valid = ("good", "fair", "damaged", "missing")
    if condition_at_return not in valid:
        raise ValueError(f"condition_at_return must be one of {valid}.")
    h.condition_at_return = condition_at_return
    h.return_date = return_date
    h.return_notes = return_notes
    db.session.commit()
    return _ser_handover(h)


def list_handovers(allocation_id: int) -> List[Dict]:
    a = db.session.get(Allocation, allocation_id)
    if a is None:
        raise ValueError(f"Allocation {allocation_id} not found.")
    items = InventoryHandover.query.filter_by(allocation_id=allocation_id).all()
    return [_ser_handover(h) for h in items]


# --------------------------------------------------------------------------- #
# Active allocation helper (used by routes)                                   #
# --------------------------------------------------------------------------- #

def _find_active_allocation_obj(employee_id: int) -> Optional[Allocation]:
    """
    Return the employee's current active Allocation ORM object (checked_in or
    confirmed covering today), falling back to the nearest upcoming confirmed/
    checked_in allocation (e.g., after a scheduled transfer).
    """
    from sqlalchemy import and_, case

    today = date.today()
    status_rank = case((Allocation.status == "checked_in", 0), else_=1)

    current = (
        Allocation.query
        .filter(
            Allocation.employee_id == employee_id,
            or_(
                Allocation.status == "checked_in",
                and_(
                    Allocation.status == "confirmed",
                    Allocation.check_in_date <= today,
                ),
            ),
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= today,
            ),
        )
        .order_by(status_rank, Allocation.check_in_date.desc())
        .first()
    )
    if current:
        return current

    return (
        Allocation.query
        .filter(
            Allocation.employee_id == employee_id,
            Allocation.status.in_(["confirmed", "checked_in"]),
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= today,
            ),
        )
        .order_by(Allocation.check_in_date.asc())
        .first()
    )


def get_active_allocation_for_employee(employee_id: int) -> Optional[Dict]:
    a = _find_active_allocation_obj(employee_id)
    return _ser_alloc(a) if a else None


def get_allocation_history(employee_id: int, page: int = 1, per_page: int = 20):
    q = (
        Allocation.query
        .filter_by(employee_id=employee_id)
        .order_by(Allocation.check_in_date.desc())
    )
    items, meta = _paginate(q, page, per_page)
    return [_ser_alloc(a) for a in items], meta
