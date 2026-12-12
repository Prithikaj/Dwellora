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


def _ser_technician(t: Technician) -> Dict[str, Any]:
    active_jobs = MaintenanceAssignment.query.filter_by(
        technician_id=t.id
    ).filter(
        MaintenanceAssignment.status.in_(["assigned", "accepted", "in_progress"])
    ).count()
    return {
        "id":          t.id,
        "full_name":   t.full_name,
        "phone":       t.phone,
        "email":       t.email,
        "speciality":  t.speciality,
        "is_active":   t.is_active,
        "active_jobs": active_jobs,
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
# AI classification (Groq — gracefully degrades)                              #
# --------------------------------------------------------------------------- #

def classify_complaint(description: str) -> Dict[str, Any]:
    """
    Use Groq to classify a maintenance complaint.

    Returns a dict with keys: category, priority, summary, recommended_category.
    Falls back to defaults if the API key is missing or the call fails.
    """
    default = {
        "category":    "other",
        "priority":    "medium",
        "summary":     description[:200],
        "ai_used":     False,
        "explanation": "AI classification not available.",
    }

    api_key = os.environ.get("GROQ_API_KEY", "")
    if not api_key:
        return default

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
        return {**default, "explanation": f"AI error: {exc}"}


def recommend_technician(category: str) -> Optional[Dict[str, Any]]:
    """
    Recommend the best available technician for a given category.

    Picks an active technician whose speciality contains the category,
    ordered by current active workload (fewest active jobs first).
    Returns None if no matching technician is found.
    """
    techs = (
        Technician.query
        .filter(Technician.is_active == True)   # noqa: E712
        .filter(Technician.speciality.ilike(f"%{category}%"))
        .all()
    )
    if not techs:
        # Fallback: any active technician with least workload
        techs = Technician.query.filter(Technician.is_active == True).all()   # noqa: E712

    if not techs:
        return None

    def _workload(t: Technician) -> int:
        return MaintenanceAssignment.query.filter_by(
            technician_id=t.id
        ).filter(
            MaintenanceAssignment.status.in_(["assigned", "accepted", "in_progress"])
        ).count()

    best = min(techs, key=_workload)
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
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_in_date <= today,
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
    room_id: Optional[int] = None,
    category: Optional[str] = None,
    priority: Optional[str] = None,
    status: Optional[str] = None,
    page: int = 1,
    per_page: int = 20,
    sort_by: str = "created_at",
    sort_dir: str = "desc",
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
    if building_id:
        q = (
            q.join(Room,     Room.id     == MaintenanceRequest.room_id)
             .join(Floor,    Floor.id    == Room.floor_id)
             .join(Building, Building.id == Floor.building_id)
             .filter(Building.id == building_id)
        )

    sort_map = {
        "created_at": MaintenanceRequest.created_at,
        "priority":   MaintenanceRequest.priority,
        "status":     MaintenanceRequest.status,
        "category":   MaintenanceRequest.category,
    }
    col = sort_map.get(sort_by, MaintenanceRequest.created_at)
    q = q.order_by(col.desc() if sort_dir == "desc" else col.asc())

    items, meta = _paginate(q, page, per_page)
    return [_ser_request(r) for r in items], meta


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
    # Create assignment row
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
    _write_history(r, old_status, "assigned", actor_id,
                   f"Assigned to {tech.full_name}.")

    # Notify resident
    if r.employee and r.employee.user:
        _notify(
            r.employee.user.id,
            "Maintenance Request Assigned",
            f"Your request #{r.id} has been assigned to technician {tech.full_name}.",
        )

    db.session.commit()
    return _ser_request(r, include_assignments=True)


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


def mark_in_progress(request_id: int, actor_id: int, notes: str = "") -> Dict:
    r = db.session.get(MaintenanceRequest, request_id)
    if r is None:
        raise ValueError(f"Request {request_id} not found.")
    if r.status not in ("assigned", "reopened"):
        raise ValueError(f"Cannot move to in_progress from '{r.status}'.")
    # Update active assignment
    active_assign = MaintenanceAssignment.query.filter_by(
        request_id=request_id, status="assigned"
    ).order_by(MaintenanceAssignment.id.desc()).first()
    if active_assign:
        active_assign.status = "in_progress"
    return _transition(request_id, "in_progress", actor_id, notes or "Work started.")


def mark_resolved(request_id: int, actor_id: int, notes: str = "") -> Dict:
    r = db.session.get(MaintenanceRequest, request_id)
    if r is None:
        raise ValueError(f"Request {request_id} not found.")
    if r.status not in ("in_progress", "assigned"):
        raise ValueError(f"Cannot resolve from '{r.status}'.")
    # Complete assignment
    active_assign = MaintenanceAssignment.query.filter_by(
        request_id=request_id,
    ).filter(
        MaintenanceAssignment.status.in_(["assigned", "in_progress"])
    ).order_by(MaintenanceAssignment.id.desc()).first()
    if active_assign:
        active_assign.status = "completed"
        active_assign.completed_at = _now()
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
    return _transition(request_id, "closed", actor_id, notes or "Request closed.")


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
    if data.get("email"):
        existing = Technician.query.filter_by(email=data["email"].strip().lower()).first()
        if existing:
            raise ValueError(f"Technician with email '{data['email']}' already exists.")
    t = Technician(
        full_name=full_name,
        phone=data.get("phone"),
        email=data.get("email", "").strip().lower() or None,
        speciality=data.get("speciality"),
        is_active=data.get("is_active", True),
    )
    db.session.add(t)
    db.session.commit()
    return _ser_technician(t)


def update_technician(tech_id: int, data: Dict) -> Dict:
    t = db.session.get(Technician, tech_id)
    if t is None:
        raise ValueError(f"Technician {tech_id} not found.")
    for field in ("full_name", "phone", "email", "speciality", "is_active"):
        if field in data and data[field] is not None:
            setattr(t, field, data[field])
    db.session.commit()
    return _ser_technician(t)


# --------------------------------------------------------------------------- #
# Overdue monitoring                                                           #
# --------------------------------------------------------------------------- #

def overdue_requests(days_open: int = 3) -> List[Dict]:
    """Return open/assigned/in_progress requests older than *days_open* days."""
    threshold = datetime.now(timezone.utc) - timedelta(days=days_open)
    q = (
        MaintenanceRequest.query
        .filter(
            MaintenanceRequest.status.in_(["open", "assigned", "in_progress", "reopened"]),
            MaintenanceRequest.created_at < threshold,
        )
        .order_by(MaintenanceRequest.created_at.asc())
    )
    return [_ser_request(r) for r in q.all()]
