"""
dwellora — Analytics service (Phase 13).

All statistics are computed from live PostgreSQL queries.
Never hardcoded values.

Provides data for:
  - Admin dashboard (full system view)
  - Manager dashboard (operational view)
  - Resident dashboard (personal view)
  - Chart.js data endpoints
"""

from __future__ import annotations

from datetime import date, datetime, timezone, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import func, or_, and_, text

from app.extensions import db
from app.models.building import Building, Floor, Room, Bed
from app.models.employee import Employee
from app.models.user import User
from app.models.allocation import Allocation, AllocationRequest
from app.models.maintenance import MaintenanceRequest
from app.models.billing import Statement, MonthlyCharge


def _today() -> date:
    return date.today()


def _active_alloc_filter(q, today: date):
    """Filter to allocations active today."""
    return q.filter(
        Allocation.status.in_(["confirmed", "checked_in"]),
        Allocation.check_in_date <= today,
        or_(
            Allocation.check_out_date.is_(None),
            Allocation.check_out_date >= today,
        ),
    )


# --------------------------------------------------------------------------- #
# Shared inventory counts                                                      #
# --------------------------------------------------------------------------- #

def _bed_status_counts(building_id: Optional[int] = None) -> Dict[str, int]:
    """Return counts of beds by physical status, optionally scoped to a building."""
    q = db.session.query(Bed.status, func.count(Bed.id)).group_by(Bed.status)
    if building_id:
        q = (
            q.join(Room,     Room.id     == Bed.room_id)
             .join(Floor,    Floor.id    == Room.floor_id)
             .join(Building, Building.id == Floor.building_id)
             .filter(Building.id == building_id)
        )
    rows = q.all()
    counts = {r[0]: r[1] for r in rows}
    return {
        "available":         counts.get("available",         0),
        "occupied":          counts.get("occupied",          0),
        "under_maintenance": counts.get("under_maintenance", 0),
        "reserved":          counts.get("reserved",          0),
        "total":             sum(counts.values()),
    }


def _active_occupancy_count(building_id: Optional[int] = None) -> int:
    """Count beds with an active allocation today."""
    today = _today()
    q = _active_alloc_filter(db.session.query(func.count(Allocation.id)), today)
    if building_id:
        q = (
            q.join(Bed,      Bed.id      == Allocation.bed_id)
             .join(Room,     Room.id     == Bed.room_id)
             .join(Floor,    Floor.id    == Room.floor_id)
             .join(Building, Building.id == Floor.building_id)
             .filter(Building.id == building_id)
        )
    return q.scalar() or 0


# --------------------------------------------------------------------------- #
# Admin dashboard                                                              #
# --------------------------------------------------------------------------- #

def admin_stats() -> Dict[str, Any]:
    today = _today()
    soon  = today + timedelta(days=30)

    bed_counts = _bed_status_counts()
    active_occ = _active_occupancy_count()
    total_beds  = bed_counts["total"]

    # Upcoming checkouts (next 30 days)
    upcoming_checkouts = (
        Allocation.query
        .filter(
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_out_date >= today,
            Allocation.check_out_date <= soon,
        )
        .order_by(Allocation.check_out_date.asc())
        .limit(10)
        .all()
    )

    # Open maintenance requests
    open_maint = MaintenanceRequest.query.filter(
        MaintenanceRequest.status.in_(["open", "assigned", "in_progress", "reopened"])
    ).count()

    # Monthly charges — current month
    yr, mo = today.year, today.month
    total_charges = db.session.query(
        func.sum(MonthlyCharge.total_amount)
    ).filter(
        MonthlyCharge.billing_year == yr,
        MonthlyCharge.billing_month == mo,
    ).scalar() or Decimal("0")

    # Contracts expiring in 30 days
    expiring_contracts = Employee.query.join(User).filter(
        User.is_active == True,                                 # noqa: E712
        Employee.contract_end_date >= today,
        Employee.contract_end_date <= soon,
    ).count()

    # Building occupancy
    buildings = Building.query.filter_by(is_active=True).order_by(Building.building_name).all()
    building_occ = []
    for b in buildings:
        bc = _bed_status_counts(b.id)
        alloc_c = _active_occupancy_count(b.id)
        total = bc["total"]
        pct = round(alloc_c / total * 100) if total > 0 else 0
        building_occ.append({
            "id": b.id, "name": b.building_name,
            "total": total, "occupied": alloc_c,
            "available": max(total - alloc_c - bc["under_maintenance"] - bc["reserved"], 0),
            "occupancy_pct": pct,
        })

    def _ser_alloc(a: Allocation):
        emp  = a.employee
        bed  = a.bed
        room = bed.room if bed else None
        bldg = room.floor.building if room else None
        return {
            "id": a.id,
            "employee_name": emp.full_name if emp else "—",
            "building_name": bldg.building_name if bldg else "—",
            "room_number":   room.room_number   if room else "—",
            "bed_number":    bed.bed_number      if bed  else "—",
            "check_out_date": str(a.check_out_date) if a.check_out_date else None,
        }

    return {
        "total_users":          User.query.count(),
        "total_employees":      Employee.query.count(),
        "active_employees":     Employee.query.join(User).filter(User.is_active == True).count(),  # noqa
        "total_buildings":      Building.query.count(),
        "active_buildings":     Building.query.filter_by(is_active=True).count(),
        "total_floors":         Floor.query.count(),
        "total_rooms":          Room.query.count(),
        "total_beds":           total_beds,
        "occupied_beds":        active_occ,
        "vacant_beds":          max(total_beds - active_occ - bed_counts["under_maintenance"] - bed_counts["reserved"], 0),
        "reserved_beds":        bed_counts["reserved"],
        "maintenance_beds":     bed_counts["under_maintenance"],
        "occupancy_pct":        round(active_occ / total_beds * 100) if total_beds > 0 else 0,
        "open_maintenance":     open_maint,
        "current_month_charges": str(total_charges),
        "expiring_contracts":   expiring_contracts,
        "pending_requests":     AllocationRequest.query.filter_by(status="pending").count(),
        "building_occupancy":   building_occ,
        "upcoming_checkouts":   [_ser_alloc(a) for a in upcoming_checkouts],
    }


# --------------------------------------------------------------------------- #
# Manager dashboard                                                            #
# --------------------------------------------------------------------------- #

def manager_stats() -> Dict[str, Any]:
    today = _today()
    soon  = today + timedelta(days=14)

    active_occ = _active_occupancy_count()
    bed_counts  = _bed_status_counts()
    total_beds  = bed_counts["total"]

    upcoming = (
        Allocation.query
        .filter(
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_out_date >= today,
            Allocation.check_out_date <= soon,
        )
        .order_by(Allocation.check_out_date.asc())
        .limit(5)
        .all()
    )

    pending_reqs = (
        AllocationRequest.query
        .filter_by(status="pending")
        .order_by(AllocationRequest.created_at.desc())
        .limit(5)
        .all()
    )

    maint_queue = (
        MaintenanceRequest.query
        .filter(MaintenanceRequest.status.in_(["open", "assigned", "in_progress", "reopened"]))
        .order_by(MaintenanceRequest.created_at.asc())
        .limit(5)
        .all()
    )

    def _ser_req(r):
        emp = r.employee
        return {
            "id": r.id, "status": r.status,
            "employee_name":       emp.full_name        if emp else "—",
            "requested_room_type": r.requested_room_type,
            "requested_check_in":  str(r.requested_check_in) if r.requested_check_in else None,
            "created_at":          r.created_at.isoformat() if r.created_at else None,
        }

    def _ser_maint(m):
        emp  = m.employee
        room = db.session.get(Room, m.room_id) if m.room_id else None
        return {
            "id": m.id, "category": m.category, "priority": m.priority, "status": m.status,
            "employee_name": emp.full_name    if emp  else "—",
            "room_number":   room.room_number if room else "—",
            "created_at":    m.created_at.isoformat() if m.created_at else None,
        }

    def _ser_checkout(a):
        emp  = a.employee
        bed  = a.bed
        room = bed.room if bed else None
        bldg = room.floor.building if room else None
        return {
            "id": a.id,
            "employee_name": emp.full_name       if emp  else "—",
            "building_name": bldg.building_name  if bldg else "—",
            "room_number":   room.room_number    if room else "—",
            "check_out_date": str(a.check_out_date) if a.check_out_date else None,
        }

    # Per-building occupancy breakdown
    buildings = Building.query.filter_by(is_active=True).order_by(Building.building_name).all()
    building_occ = []
    for b in buildings:
        bc = _bed_status_counts(b.id)
        alloc_c = _active_occupancy_count(b.id)
        total = bc["total"]
        pct = round(alloc_c / total * 100) if total > 0 else 0
        building_occ.append({
            "id": b.id, "name": b.building_name,
            "total": total, "occupied": alloc_c,
            "available": max(total - alloc_c - bc["under_maintenance"] - bc["reserved"], 0),
            "occupancy_pct": pct,
        })

    return {
        "total_residents":    Employee.query.join(User).filter(User.is_active == True).count(),  # noqa
        "available_beds":     max(total_beds - active_occ - bed_counts["under_maintenance"] - bed_counts["reserved"], 0),
        "occupied_beds":      active_occ,
        "total_beds":         total_beds,
        "occupancy_pct":      round(active_occ / total_beds * 100) if total_beds > 0 else 0,
        "pending_requests":   AllocationRequest.query.filter_by(status="pending").count(),
        "open_maintenance":   MaintenanceRequest.query.filter(
                                  MaintenanceRequest.status.in_(["open","assigned","in_progress","reopened"])
                              ).count(),
        "building_occupancy": building_occ,
        "upcoming_checkouts": [_ser_checkout(a) for a in upcoming],
        "pending_requests_list": [_ser_req(r) for r in pending_reqs],
        "maintenance_queue":  [_ser_maint(m) for m in maint_queue],
    }


# --------------------------------------------------------------------------- #
# Resident dashboard                                                           #
# --------------------------------------------------------------------------- #

def resident_stats(employee_id: int) -> Dict[str, Any]:
    today = _today()

    # Active allocation
    alloc = (
        Allocation.query
        .filter(
            Allocation.employee_id == employee_id,
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_in_date <= today,
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= today,
            ),
        )
        .first()
    )

    alloc_data = None
    if alloc:
        bed  = alloc.bed
        room = bed.room if bed else None
        flr  = room.floor if room else None
        bldg = flr.building if flr else None
        alloc_data = {
            "id":             alloc.id,
            "status":         alloc.status,
            "building_name":  bldg.building_name  if bldg else "—",
            "floor_name":     flr.floor_name       if flr  else "—",
            "room_number":    room.room_number     if room else "—",
            "room_type":      room.room_type       if room else "—",
            "bed_number":     bed.bed_number       if bed  else "—",
            "check_in_date":  str(alloc.check_in_date),
            "check_out_date": str(alloc.check_out_date) if alloc.check_out_date else None,
        }

    # Latest request
    latest_request = (
        AllocationRequest.query
        .filter_by(employee_id=employee_id)
        .order_by(AllocationRequest.created_at.desc())
        .first()
    )

    # Maintenance requests
    maint_count = MaintenanceRequest.query.filter(
        MaintenanceRequest.employee_id == employee_id,
        MaintenanceRequest.status.in_(["open", "assigned", "in_progress", "reopened"]),
    ).count()

    # Latest statement
    latest_stmt = (
        Statement.query
        .filter_by(employee_id=employee_id)
        .filter(Statement.status.in_(["issued", "paid", "deducted", "overdue"]))
        .order_by(Statement.billing_year.desc(), Statement.billing_month.desc())
        .first()
    )

    # Expiry reminders (visa, ID, contract)
    emp = db.session.get(Employee, employee_id)
    reminders = []
    if emp:
        soon = today + timedelta(days=60)
        if emp.visa_expiry_date and emp.visa_expiry_date <= soon:
            reminders.append({"type": "visa", "expires": str(emp.visa_expiry_date)})
        if emp.id_expiry_date and emp.id_expiry_date <= soon:
            reminders.append({"type": "id", "expires": str(emp.id_expiry_date)})
        if emp.contract_end_date and emp.contract_end_date <= soon:
            reminders.append({"type": "contract", "expires": str(emp.contract_end_date)})

    return {
        "current_allocation": alloc_data,
        "latest_request": {
            "id": latest_request.id,
            "status": latest_request.status,
        } if latest_request else None,
        "open_maintenance":   maint_count,
        "latest_statement": {
            "id":          latest_stmt.id,
            "period":      f"{latest_stmt.billing_year}-{latest_stmt.billing_month:02d}",
            "net_payable": str(latest_stmt.net_payable),
            "status":      latest_stmt.status,
        } if latest_stmt else None,
        "expiry_reminders": reminders,
    }


# --------------------------------------------------------------------------- #
# Chart data endpoints                                                         #
# --------------------------------------------------------------------------- #

def chart_occupancy_by_building() -> Dict[str, Any]:
    """Bar chart: occupancy % per active building."""
    buildings = Building.query.filter_by(is_active=True).order_by(Building.building_name).all()
    labels, occupied_data, available_data = [], [], []

    for b in buildings:
        bc    = _bed_status_counts(b.id)
        total = bc["total"]
        occ   = _active_occupancy_count(b.id)
        avail = max(total - occ - bc["under_maintenance"] - bc["reserved"], 0)
        labels.append(b.building_name)
        occupied_data.append(occ)
        available_data.append(avail)

    return {
        "labels": labels,
        "datasets": [
            {"label": "Occupied",  "data": occupied_data,  "backgroundColor": "#2563eb"},
            {"label": "Available", "data": available_data, "backgroundColor": "#16a34a"},
        ],
    }


def chart_monthly_trends(months: int = 6) -> Dict[str, Any]:
    """Line chart: active allocation count per month over last N months."""
    today    = _today()
    labels   = []
    counts   = []

    for i in range(months - 1, -1, -1):
        # First day of target month
        yr = today.year
        mo = today.month - i
        while mo <= 0:
            mo += 12; yr -= 1
        first = date(yr, mo, 1)
        import calendar
        last  = date(yr, mo, calendar.monthrange(yr, mo)[1])
        labels.append(f"{yr}-{mo:02d}")

        c = Allocation.query.filter(
            Allocation.status.in_(["confirmed", "checked_in", "checked_out"]),
            Allocation.check_in_date <= last,
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= first,
            ),
        ).count()
        counts.append(c)

    return {
        "labels": labels,
        "datasets": [{"label": "Active Allocations", "data": counts,
                      "borderColor": "#2563eb", "backgroundColor": "rgba(37,99,235,.1)",
                      "fill": True, "tension": 0.4}],
    }


def chart_maintenance_by_category() -> Dict[str, Any]:
    """Doughnut chart: maintenance requests by category."""
    rows = (
        db.session.query(MaintenanceRequest.category, func.count(MaintenanceRequest.id))
        .group_by(MaintenanceRequest.category)
        .all()
    )
    colors = ["#2563eb","#16a34a","#d97706","#dc2626","#7c3aed","#0891b2","#059669","#6b7280"]
    labels = [r[0] for r in rows]
    data   = [r[1] for r in rows]
    return {
        "labels": labels,
        "datasets": [{"data": data,
                      "backgroundColor": colors[:len(labels)]}],
    }


def chart_monthly_charges(months: int = 6) -> Dict[str, Any]:
    """Bar chart: total monthly charges per billing period."""
    today  = _today()
    labels = []
    totals = []

    for i in range(months - 1, -1, -1):
        yr = today.year
        mo = today.month - i
        while mo <= 0:
            mo += 12; yr -= 1
        labels.append(f"{yr}-{mo:02d}")
        total = db.session.query(func.sum(MonthlyCharge.total_amount)).filter(
            MonthlyCharge.billing_year  == yr,
            MonthlyCharge.billing_month == mo,
        ).scalar() or 0
        totals.append(float(total))

    return {
        "labels": labels,
        "datasets": [{"label": "Total Charges", "data": totals,
                      "backgroundColor": "#2563eb"}],
    }


def chart_occupancy_projection(months: int = 3) -> Dict[str, Any]:
    """Line chart: 3-month occupancy projection based on confirmed future allocations."""
    today  = _today()
    labels = []
    counts = []
    import calendar

    for i in range(months):
        yr = today.year
        mo = today.month + i
        while mo > 12:
            mo -= 12; yr += 1
        first = date(yr, mo, 1)
        last  = date(yr, mo, calendar.monthrange(yr, mo)[1])
        labels.append(f"{yr}-{mo:02d}")

        c = Allocation.query.filter(
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_in_date <= last,
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= first,
            ),
        ).count()
        counts.append(c)

    return {
        "labels": labels,
        "datasets": [{"label": "Projected Occupancy", "data": counts,
                      "borderColor": "#06b6d4", "backgroundColor": "rgba(6,182,212,.1)",
                      "fill": True, "tension": 0.4, "borderDash": [5, 5]}],
    }
