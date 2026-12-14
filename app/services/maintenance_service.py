"""
dwellora — Maintenance service (Phase 11).

Covers the full maintenance lifecycle:
  - Residents raise requests for their allocated room.
  - Managers filter, assign technicians, change priority.
  - Technicians update progress and mark resolved.
  - Every status transition writes MaintenanceHistory.
  - AI-powered complaint classification via Groq (gracefully degrades).

STATUS FLOW:
  open → assigned → in_progress → resolved → closed
                                            → reopened → assigned …
"""

from __future__ import annotations

import os
from datetime import datetime, timezone, date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import or_, func

from app.extensions import db
from app.models.maintenance import (
    MaintenanceRequest,
    MaintenanceAssignment,
    MaintenanceHistory,
    Technician,
    MAINTENANCE_CATEGORIES,
    MAINTENANCE_PRIORITIES,
    MAINTENANCE_STATUSES,
    TECHNICIAN_AVAILABILITY,
)
from app.models.notification import Notification
from app.models.building import Room, Floor, Building
from app.models.employee import Employee
from app.models.allocation import Allocation


# --------------------------------------------------------------------------- #
# Serializers                                                                  #
# --------------------------------------------------------------------------- #

def _ser_request(r: MaintenanceRequest, include_assignments: bool = False) -> Dict[str, Any]:
    room  = db.session.get(Room, r.room_id)  if r.room_id  else None
    floor = room.floor if room else None
    bldg  = floor.building if floor else None
    emp   = r.employee

    data: Dict[str, Any] = {
        "id":           r.id,
        "employee_id":  r.employee_id,
        "employee_name": emp.full_name if emp else None,
        "room_id":      r.room_id,
        "room_number":  room.room_number if room else None,
        "floor_name":   floor.floor_name if floor else None,
        "building_id":  bldg.id          if bldg  else None,
        "building_name": bldg.building_name if bldg else None,
        "category":     r.category,
        "description":  r.description,
        "priority":     r.priority,
        "status":       r.status,
        "image_path":   r.image_path,
        "resolved_at":  r.resolved_at.isoformat() if r.resolved_at else None,
        "created_at":   r.created_at.isoformat()  if r.created_at  else None,
        "updated_at":   r.updated_at.isoformat()  if r.updated_at  else None,
    }
    if include_assignments:
        assignments = MaintenanceAssignment.query.filter_by(request_id=r.id).all()
        data["assignments"] = [_ser_assignment(a) for a in assignments]
    return data


def _ser_assignment(a: MaintenanceAssignment) -> Dict[str, Any]:
    tech = a.technician
    return {
        "id":            a.id,
        "request_id":    a.request_id,
        "technician_id": a.technician_id,
        "technician_name": tech.full_name if tech else None,
        "technician_phone": tech.phone    if tech else None,
        "status":        a.status,
        "notes":         a.notes,
        "scheduled_at":  a.scheduled_at.isoformat() if a.scheduled_at else None,
        "completed_at":  a.completed_at.isoformat() if a.completed_at else None,
    }


def _active_job_count(tech_id: int) -> int:
    """Count active (unsolved) assignments for a technician."""
    return (
        MaintenanceAssignment.query
        .join(MaintenanceRequest, MaintenanceRequest.id == MaintenanceAssignment.request_id)
        .filter(
            MaintenanceAssignment.technician_id == tech_id,
            MaintenanceAssignment.status.in_(["assigned", "accepted", "in_progress"]),
            MaintenanceRequest.status.in_(["open", "assigned", "in_progress", "reopened"]),
        )
        .count()
    )


def _ser_technician(t: Technician) -> Dict[str, Any]:
    active_jobs = _active_job_count(t.id)
    avail = getattr(t, "availability_status", None) or "available"
    if not t.is_active or avail == "off_duty":
        effective_status = "off_duty"
    elif avail == "busy" or active_jobs > 0:
        effective_status = "busy"
    else:
        effective_status = "available"
    return {
        "id":                  t.id,
        "full_name":           t.full_name,
        "phone":               t.phone,
        "email":               t.email,
        "speciality":          t.speciality,
        "assigned_buildings":  getattr(t, "assigned_buildings", None),
        "availability_status": avail,
        "effective_status":    effective_status,
        "is_active":           t.is_active,
        "active_jobs":         active_jobs,
    }


def _ser_history(h: MaintenanceHistory) -> Dict[str, Any]:
    return {
        "id":          h.id,
        "request_id":  h.request_id,
        "old_status":  h.old_status,
        "new_status":  h.new_status,
        "notes":       h.notes,
        "changed_at":  h.changed_at.isoformat() if h.changed_at else None,
    }


def _write_history(req: MaintenanceRequest, old: Optional[str],
                   new: str, actor_id: Optional[int], notes: str = "") -> None:
    db.session.add(MaintenanceHistory(
        request_id=req.id,
        old_status=old,
        new_status=new,
        changed_by_id=actor_id,
        notes=notes,
    ))


def _paginate(query, page: int, per_page: int) -> Tuple[List, Dict]:
    total = query.count()
    items = query.offset((page - 1) * per_page).limit(per_page).all()
    pages = max(1, (total + per_page - 1) // per_page)
    return items, {"page": page, "per_page": per_page, "total": total,
                   "pages": pages, "has_next": page < pages, "has_prev": page > 1}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _notify(user_id: int, title: str, message: str, notif_type: str = "maintenance") -> None:
    """Write an in-app notification. Never raises."""
    try:
        db.session.add(Notification(
            user_id=user_id, title=title,
            message=message, notif_type=notif_type,
        ))
        db.session.flush()
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# AI classification (Groq with smart keyword fallback)                        #
# --------------------------------------------------------------------------- #

_CATEGORY_KEYWORDS: Dict[str, tuple] = {
    "plumbing": (
        "tap", "faucet", "pipe", "leak", "leaking", "drip", "dripping",
        "sink", "toilet", "flush", "drain", "clog", "clogged", "blocked",
        "shower", "bathroom", "water", "geyser", "basin", "sewage", "plumbing",
        "overflow", "valve", "washbasin",
    ),
    "electrical": (
        "light", "bulb", "switch", "socket", "plug", "outlet", "power",
        "wire", "wiring", "spark", "sparking", "short circuit", "breaker",
        "fuse", "trip", "tripping", "fan", "lamp", "voltage", "shock",
        "electric", "electrical", "tube light", "blackout",
    ),
    "hvac": (
        "ac", "a/c", "air conditioner", "air conditioning", "cooling", "cool",
        "heater", "heating", "thermostat", "vent", "ventilation", "duct",
        "hvac", "humid", "chiller", "warm room", "hot room", "no cooling",
    ),
    "furniture": (
        "bed", "mattress", "chair", "table", "desk", "cupboard", "wardrobe",
        "closet", "shelf", "drawer", "cabinet", "sofa", "couch", "stool",
        "bunk", "furniture", "hinge", "handle", "study table", "bedframe",
    ),
    "appliance": (
        "fridge", "refrigerator", "microwave", "oven", "stove", "washer",
        "washing machine", "dryer", "kettle", "toaster", "tv", "television",
        "iron", "induction", "dispenser", "appliance", "water purifier",
    ),
    "cleaning": (
        "clean", "cleaning", "dirty", "dust", "trash", "garbage", "stain",
        "smell", "odor", "odour", "pest", "cockroach", "ant", "mouse",
        "rat", "bug", "mold", "mould", "hygiene", "sweep", "mop", "sanit",
    ),
    "structural": (
        "wall", "ceiling", "roof", "floor", "tile", "tiles", "window",
        "glass", "door", "lock", "latch", "key", "crack", "paint",
        "peeling", "plaster", "damp", "seepage", "balcony", "railing",
    ),
}

_URGENT_KEYWORDS = (
    "urgent", "emergency", "immediately", "asap", "fire", "smoke",
    "sparking", "shock", "flood", "flooding", "burst", "no water",
    "no power", "locked out", "broken lock", "gas", "danger", "hazard",
    "critical",
)
_HIGH_KEYWORDS = (
    "high priority", "high", "serious", "major", "unusable", "not working",
    "completely broken", "badly", "severe", "overflow", "cannot sleep",
)
_LOW_KEYWORDS = (
    "low priority", "low", "minor", "small", "cosmetic", "whenever",
    "not urgent", "slight",
)


def _rule_classify_complaint(description: str, reason: str = "") -> Dict[str, Any]:
    """Deterministic keyword fallback when Groq is unconfigured or unreachable."""
    import re

    text = f" {(description or '').lower()} "
    best_cat = "other"
    best_hits = 0

    for cat, words in _CATEGORY_KEYWORDS.items():
        hits = 0
        for w in words:
            if " " in w or "/" in w:
                if w in text:
                    hits += 2
            elif re.search(rf"\b{re.escape(w)}\b", text):
                hits += 1
        if hits > best_hits:
            best_hits = hits
            best_cat = cat

    priority = "medium"
    if any(re.search(rf"\b{re.escape(w)}\b", text) if " " not in w else (w in text) for w in _URGENT_KEYWORDS):
        priority = "urgent"
    elif any(re.search(rf"\b{re.escape(w)}\b", text) if " " not in w else (w in text) for w in _HIGH_KEYWORDS):
        priority = "high"
    elif any(re.search(rf"\b{re.escape(w)}\b", text) if " " not in w else (w in text) for w in _LOW_KEYWORDS):
        priority = "low"

    if best_cat != "other":
        explanation = f"Smart rule match: detected {best_cat} issue ({priority} suggested)."
    else:
        explanation = reason or "AI classification not available; defaulted to other / medium."

    return {
        "category":    best_cat,
        "priority":    priority,
        "summary":     (description or "")[:200],
        "ai_used":     False,
        "explanation": explanation,
    }


def classify_complaint(description: str) -> Dict[str, Any]:
    """
    Use Groq to classify a maintenance complaint.

    Returns a dict with keys: category, priority, summary, ai_used, explanation.
    Falls back to keyword classification if the API key is missing or the call fails.
    """
    api_key = os.environ.get("GROQ_API_KEY", "")
    if not api_key:
        return _rule_classify_complaint(description)

    try:
        from groq import Groq
        from flask import current_app

        model = current_app.config.get("GROQ_MODEL", "llama3-8b-8192")
        client = Groq(api_key=api_key)

        prompt = f"""You are a maintenance request classifier for a residential accommodation system.

Analyze the complaint below and respond with ONLY valid JSON (no markdown, no explanation outside JSON):
{{
  "category": "<one of: electrical, plumbing, hvac, furniture, appliance, cleaning, structural, other>",
  "priority": "<one of: low, medium, high, urgent>",
  "summary": "<one sentence summary of the issue>",
  "explanation": "<brief reasoning>"
}}

Complaint: {description}"""

        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            max_tokens=300,
        )

        import json
        raw = response.choices[0].message.content.strip()
        # Strip markdown code fences if present
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        parsed = json.loads(raw)

        # Validate values against allowed sets
        category = parsed.get("category", "other")
        priority = parsed.get("priority", "medium")
        if category not in MAINTENANCE_CATEGORIES:
            category = "other"
        if priority not in MAINTENANCE_PRIORITIES:
            priority = "medium"

        return {
            "category":    category,
            "priority":    priority,
            "summary":     parsed.get("summary", description[:200]),
            "ai_used":     True,
            "explanation": parsed.get("explanation", ""),
        }
    except Exception as exc:
        return _rule_classify_complaint(description, reason=f"AI fallback ({exc})")


def recommend_technician(category: str, building_name: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    Recommend the best available technician for a given category (and optional building).

    Excludes inactive and off-duty technicians; prefers matching speciality
    and building coverage, ordered by fewest active jobs and availability.
    """
    base = Technician.query.filter(
        Technician.is_active == True,  # noqa: E712
        Technician.availability_status != "off_duty",
    )
    techs = base.filter(Technician.speciality.ilike(f"%{category}%")).all()
    if not techs:
        techs = base.all()
    if not techs:
        return None

    b_low = (building_name or "").strip().lower()

    def _score(t: Technician):
        active_cnt = _active_job_count(t.id)
        b_text = (t.assigned_buildings or "").lower()
        b_mismatch = 0 if (not b_low or not b_text or b_low in b_text) else 1
        busy_flag = 1 if (t.availability_status == "busy" or active_cnt > 0) else 0
        return (b_mismatch, busy_flag, active_cnt, t.id)

    best = min(techs, key=_score)
    return _ser_technician(best)


# --------------------------------------------------------------------------- #
# Validation helpers                                                           #
# --------------------------------------------------------------------------- #

def _validate_resident_room(employee_id: int, room_id: int) -> None:
    """
    Raise ValueError if the employee does not currently occupy this room.

    Managers / admins bypass this check (caller decides whether to call it).
    """
    today = date.today()
    from app.models.building import Bed
    alloc = (
        db.session.query(Allocation)
        .join(Bed, Bed.id == Allocation.bed_id)
        .join(Room, Room.id == Bed.room_id)
        .filter(
            Allocation.employee_id == employee_id,
            Room.id == room_id,
            or_(
                Allocation.status == "checked_in",
                db.and_(
                    Allocation.status == "confirmed",
                    Allocation.check_in_date <= today,
                ),
            ),
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= today,
            ),
        )
        .first()
    )
    if alloc is None:
        raise ValueError("You can only raise maintenance requests for your currently allocated room.")


# --------------------------------------------------------------------------- #
# Maintenance request CRUD                                                     #
# --------------------------------------------------------------------------- #

def raise_request(
    employee_id: int,
    room_id: int,
    category: str,
    description: str,
    priority: str,
    image_path: Optional[str] = None,
    actor_role: str = "resident",
) -> Dict:
    """
    Resident raises a maintenance request.

    For residents, validates they currently occupy the room.
    Managers may raise on behalf of any room.
    """
    if category not in MAINTENANCE_CATEGORIES:
        raise ValueError(f"category must be one of {MAINTENANCE_CATEGORIES}.")
    if priority not in MAINTENANCE_PRIORITIES:
        raise ValueError(f"priority must be one of {MAINTENANCE_PRIORITIES}.")
    if not description or len(description.strip()) < 10:
        raise ValueError("description must be at least 10 characters.")

    room = db.session.get(Room, room_id)
    if room is None:
        raise ValueError(f"Room {room_id} not found.")

    if actor_role == "resident":
        _validate_resident_room(employee_id, room_id)

    # Prevent duplicate active requests for the same room/category or identical open description
    active_statuses = ("open", "assigned", "in_progress", "reopened")
    norm_desc = description.strip().lower()
    existing = (
        MaintenanceRequest.query
        .filter(
            MaintenanceRequest.room_id == room_id,
            MaintenanceRequest.status.in_(active_statuses),
            or_(
                MaintenanceRequest.category == category,
                db.and_(
                    MaintenanceRequest.employee_id == employee_id,
                    func.lower(func.trim(MaintenanceRequest.description)) == norm_desc,
                ),
            ),
        )
        .order_by(MaintenanceRequest.id.desc())
        .first()
    )
    if existing is not None:
        st_lbl = existing.status.replace("_", " ")
        raise ValueError(
            f"An active maintenance request (#{existing.id}, status: {st_lbl}) "
            f"for this {existing.category} issue in this room already exists. "
            "No duplicate request was created."
        )

    req = MaintenanceRequest(
        employee_id=employee_id,
        room_id=room_id,
        category=category,
        description=description.strip(),
        priority=priority,
        status="open",
        image_path=image_path,
    )
    db.session.add(req)
    db.session.flush()
    _write_history(req, None, "open", None, "Request raised.")
    db.session.commit()

    try:
        from app.services.notification_service import on_maintenance_raised
        on_maintenance_raised(employee_id, req.id, category)
    except Exception:
        pass

    return _ser_request(req)


def list_requests(
    employee_id: Optional[int] = None,
    building_id: Optional[int] = None,
    building_ids: Optional[List[int]] = None,
    room_id: Optional[int] = None,
    category: Optional[str] = None,
    priority: Optional[str] = None,
    status: Optional[str] = None,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "created_at",
    sort_dir: str = "desc",
    include_assignments: bool = False,
) -> Tuple[List[Dict], Dict]:
    q = MaintenanceRequest.query

    if employee_id:
        q = q.filter(MaintenanceRequest.employee_id == employee_id)
    if room_id:
        q = q.filter(MaintenanceRequest.room_id == room_id)
    if category:
        q = q.filter(MaintenanceRequest.category == category)
    if priority:
        q = q.filter(MaintenanceRequest.priority == priority)
    if status:
        q = q.filter(MaintenanceRequest.status == status)
    if building_id or building_ids is not None:
        q = (
            q.join(Room,     Room.id     == MaintenanceRequest.room_id)
             .join(Floor,    Floor.id    == Room.floor_id)
             .join(Building, Building.id == Floor.building_id)
        )
        if building_id:
            q = q.filter(Building.id == building_id)
        if building_ids is not None:
            if not building_ids:
                q = q.filter(Building.id == -1)
            else:
                q = q.filter(Building.id.in_(building_ids))

    sort_map = {
        "created_at": MaintenanceRequest.created_at,
        "priority":   MaintenanceRequest.priority,
        "status":     MaintenanceRequest.status,
        "category":   MaintenanceRequest.category,
    }
    col = sort_map.get(sort_by, MaintenanceRequest.created_at)
    q = q.order_by(col.desc() if sort_dir == "desc" else col.asc())

    items, meta = _paginate(q, page, per_page)
    return [_ser_request(r, include_assignments=include_assignments) for r in items], meta


def get_request(request_id: int, include_assignments: bool = True) -> Dict:
    r = db.session.get(MaintenanceRequest, request_id)
    if r is None:
        raise ValueError(f"Maintenance request {request_id} not found.")
    return _ser_request(r, include_assignments=include_assignments)


def get_history(request_id: int) -> List[Dict]:
    r = db.session.get(MaintenanceRequest, request_id)
    if r is None:
        raise ValueError(f"Maintenance request {request_id} not found.")
    history = MaintenanceHistory.query.filter_by(request_id=request_id).order_by(
        MaintenanceHistory.changed_at.asc()
    ).all()
    return [_ser_history(h) for h in history]


def update_priority(request_id: int, priority: str, actor_id: int) -> Dict:
    if priority not in MAINTENANCE_PRIORITIES:
        raise ValueError(f"priority must be one of {MAINTENANCE_PRIORITIES}.")
    r = db.session.get(MaintenanceRequest, request_id)
    if r is None:
        raise ValueError(f"Maintenance request {request_id} not found.")
    r.priority = priority
    db.session.commit()
    return _ser_request(r)


# --------------------------------------------------------------------------- #
# Assignment                                                                   #
# --------------------------------------------------------------------------- #

def assign_technician(
    request_id: int,
    technician_id: int,
    actor_id: int,
    notes: Optional[str] = None,
    scheduled_at: Optional[datetime] = None,
) -> Dict:
    """Assign (or reassign) a technician to a maintenance request."""
    r = db.session.get(MaintenanceRequest, request_id)
    if r is None:
        raise ValueError(f"Maintenance request {request_id} not found.")
    if r.status in ("resolved", "closed"):
        raise ValueError(f"Cannot assign technician to a {r.status} request.")

    tech = db.session.get(Technician, technician_id)
    if tech is None:
        raise ValueError(f"Technician {technician_id} not found.")
    if not tech.is_active:
        raise ValueError(f"Technician {tech.full_name} is not active.")

    old_status = r.status
    # Mark any prior active assignment as reassigned
    prior = MaintenanceAssignment.query.filter_by(request_id=request_id).filter(
        MaintenanceAssignment.status.in_(["assigned", "accepted", "in_progress"])
    ).all()
    for prev in prior:
        prev.status = "reassigned"

    assignment = MaintenanceAssignment(
        request_id=request_id,
        technician_id=technician_id,
        assigned_by_id=actor_id,
        status="assigned",
        notes=notes,
        scheduled_at=scheduled_at,
    )
    db.session.add(assignment)
    r.status = "assigned"

    contact = ", ".join(x for x in (tech.phone, tech.email) if x) or "operational directory"
    dispatch_notice = f"Assignment dispatched to {tech.full_name} ({contact})."
    _write_history(r, old_status, "assigned", actor_id,
                   f"Assigned to {tech.full_name}. {dispatch_notice}")

    # Notify resident
    if r.employee and r.employee.user:
        _notify(
            r.employee.user.id,
            "Maintenance Request Assigned",
            f"Your request #{r.id} has been assigned to technician {tech.full_name}.",
        )
    # Record operational dispatch alert for manager/admin workflow
    if actor_id:
        room = db.session.get(Room, r.room_id) if r.room_id else None
        room_lbl = f"Room {room.room_number}" if room else f"Request #{r.id}"
        _notify(
            actor_id,
            "Technician Dispatched",
            f"{tech.full_name} assigned to {room_lbl} ({r.category}, #{r.id}). Notification logged via {contact}.",
        )

    db.session.commit()
    out = _ser_request(r, include_assignments=True)
    out["dispatch_notice"] = dispatch_notice
    return out


# --------------------------------------------------------------------------- #
# Status transitions                                                           #
# --------------------------------------------------------------------------- #

def _transition(request_id: int, new_status: str,
                actor_id: int, notes: str = "") -> Dict:
    """Generic status transition with history write."""
    r = db.session.get(MaintenanceRequest, request_id)
    if r is None:
        raise ValueError(f"Maintenance request {request_id} not found.")
    old = r.status
    r.status = new_status
    if new_status == "resolved":
        r.resolved_at = _now()
    _write_history(r, old, new_status, actor_id, notes)
    db.session.commit()
    return _ser_request(r, include_assignments=True)


def _complete_request_assignments(request_id: int) -> None:
    """Mark all open assignments for *request_id* completed so technician workload drops."""
    open_assigns = (
        MaintenanceAssignment.query
        .filter_by(request_id=request_id)
        .filter(MaintenanceAssignment.status.in_(["assigned", "accepted", "in_progress"]))
        .all()
    )
    touched_tech_ids = set()
    now_ts = _now()
    for assign in open_assigns:
        assign.status = "completed"
        assign.completed_at = now_ts
        touched_tech_ids.add(assign.technician_id)
    db.session.flush()
    for tid in touched_tech_ids:
        tech = db.session.get(Technician, tid)
        if tech and tech.availability_status == "busy" and _active_job_count(tid) == 0:
            tech.availability_status = "available"


def mark_in_progress(request_id: int, actor_id: int, notes: str = "") -> Dict:
    r = db.session.get(MaintenanceRequest, request_id)
    if r is None:
        raise ValueError(f"Request {request_id} not found.")
    if r.status not in ("assigned", "reopened"):
        raise ValueError(f"Cannot move to in_progress from '{r.status}'.")
    active_assign = (
        MaintenanceAssignment.query
        .filter_by(request_id=request_id)
        .filter(MaintenanceAssignment.status.in_(["assigned", "accepted"]))
        .order_by(MaintenanceAssignment.id.desc())
        .first()
    )
    if active_assign:
        active_assign.status = "in_progress"
    return _transition(request_id, "in_progress", actor_id, notes or "Work started.")


def mark_resolved(request_id: int, actor_id: int, notes: str = "") -> Dict:
    r = db.session.get(MaintenanceRequest, request_id)
    if r is None:
        raise ValueError(f"Request {request_id} not found.")
    if r.status not in ("in_progress", "assigned"):
        raise ValueError(f"Cannot resolve from '{r.status}'.")
    _complete_request_assignments(request_id)
    result = _transition(request_id, "resolved", actor_id, notes or "Issue resolved.")
    # Notify resident
    if r.employee and r.employee.user:
        _notify(r.employee.user.id, "Maintenance Resolved",
                f"Your request #{r.id} has been resolved.")
    return result


def close_request(request_id: int, actor_id: int, notes: str = "") -> Dict:
    r = db.session.get(MaintenanceRequest, request_id)
    if r is None:
        raise ValueError(f"Request {request_id} not found.")
    if r.status != "resolved":
        raise ValueError(f"Can only close a resolved request (current: '{r.status}').")
    _complete_request_assignments(request_id)
    result = _transition(request_id, "closed", actor_id, notes or "Work verified and request closed.")
    if r.employee and r.employee.user:
        _notify(
            r.employee.user.id,
            "Maintenance Request Verified & Closed",
            f"Your maintenance request #{r.id} has been verified and closed.",
        )
        db.session.commit()
    return result


def reopen_request(request_id: int, actor_id: int, notes: str = "") -> Dict:
    r = db.session.get(MaintenanceRequest, request_id)
    if r is None:
        raise ValueError(f"Request {request_id} not found.")
    if r.status not in ("resolved", "closed"):
        raise ValueError(f"Can only reopen resolved/closed requests (current: '{r.status}').")
    return _transition(request_id, "reopened", actor_id, notes or "Request reopened.")


def update_work_notes(assignment_id: int, notes: str, actor_id: int) -> Dict:
    a = db.session.get(MaintenanceAssignment, assignment_id)
    if a is None:
        raise ValueError(f"Assignment {assignment_id} not found.")
    a.notes = notes
    db.session.commit()
    return _ser_assignment(a)


# --------------------------------------------------------------------------- #
# Technician CRUD                                                              #
# --------------------------------------------------------------------------- #

def list_technicians(active_only: bool = True) -> List[Dict]:
    q = Technician.query
    if active_only:
        q = q.filter(Technician.is_active == True)   # noqa: E712
    return [_ser_technician(t) for t in q.order_by(Technician.full_name).all()]


def get_technician(tech_id: int) -> Dict:
    t = db.session.get(Technician, tech_id)
    if t is None:
        raise ValueError(f"Technician {tech_id} not found.")
    return _ser_technician(t)


def create_technician(data: Dict) -> Dict:
    full_name = (data.get("full_name") or "").strip()
    if not full_name:
        raise ValueError("full_name is required.")
    email = (data.get("email") or "").strip().lower() or None
    if email:
        existing = Technician.query.filter_by(email=email).first()
        if existing:
            raise ValueError(f"Technician with email '{data['email']}' already exists.")
    avail = (data.get("availability_status") or "available").strip().lower()
    if avail not in TECHNICIAN_AVAILABILITY:
        raise ValueError(f"availability_status must be one of {TECHNICIAN_AVAILABILITY}.")
    t = Technician(
        full_name=full_name,
        phone=(data.get("phone") or "").strip() or None,
        email=email,
        speciality=(data.get("speciality") or "").strip() or None,
        assigned_buildings=(data.get("assigned_buildings") or "").strip() or None,
        availability_status=avail,
        is_active=bool(data.get("is_active", True)),
    )
    db.session.add(t)
    db.session.commit()
    return _ser_technician(t)


def update_technician(tech_id: int, data: Dict) -> Dict:
    t = db.session.get(Technician, tech_id)
    if t is None:
        raise ValueError(f"Technician {tech_id} not found.")
    if "availability_status" in data and data["availability_status"] is not None:
        avail = str(data["availability_status"]).strip().lower()
        if avail not in TECHNICIAN_AVAILABILITY:
            raise ValueError(f"availability_status must be one of {TECHNICIAN_AVAILABILITY}.")
        t.availability_status = avail
    if "email" in data:
        new_email = (data.get("email") or "").strip().lower() or None
        if new_email and new_email != t.email:
            dup = Technician.query.filter_by(email=new_email).first()
            if dup and dup.id != t.id:
                raise ValueError(f"Technician with email '{new_email}' already exists.")
        t.email = new_email
    for field in ("full_name", "phone", "speciality", "assigned_buildings"):
        if field in data and data[field] is not None:
            val = str(data[field]).strip()
            if field == "full_name" and not val:
                raise ValueError("full_name cannot be empty.")
            setattr(t, field, val or None)
    if "is_active" in data and data["is_active"] is not None:
        t.is_active = bool(data["is_active"])
    db.session.commit()
    return _ser_technician(t)


# --------------------------------------------------------------------------- #
# Overdue monitoring                                                           #
# --------------------------------------------------------------------------- #

def overdue_requests(days_open: int = 3, building_ids: Optional[List[int]] = None) -> List[Dict]:
    """Return open/assigned/in_progress requests older than *days_open* days."""
    threshold = datetime.now(timezone.utc) - timedelta(days=days_open)
    q = (
        MaintenanceRequest.query
        .filter(
            MaintenanceRequest.status.in_(["open", "assigned", "in_progress", "reopened"]),
            MaintenanceRequest.created_at < threshold,
        )
    )
    if building_ids is not None:
        if not building_ids:
            return []
        q = (
            q.join(Room, Room.id == MaintenanceRequest.room_id)
             .join(Floor, Floor.id == Room.floor_id)
             .join(Building, Building.id == Floor.building_id)
             .filter(Building.id.in_(building_ids))
        )
    q = q.order_by(MaintenanceRequest.created_at.asc())
    return [_ser_request(r) for r in q.all()]
