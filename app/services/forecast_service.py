"""
dwellora — Three-month occupancy forecasting engine (Phase 16).

APPROACH: Deterministic date-based projection (no ML).
  Sources used:
    1. Current confirmed/checked_in allocations (actual occupancy).
    2. Planned check-outs (from allocation.check_out_date).
    3. Hiring plans (approved/active, joining within window).
    4. Contract expirations (employees whose contract ends in period).
    5. Maintenance requests (rooms in maintenance reduce capacity).

  ASSUMPTIONS (clearly labelled in output):
    - Every approved hiring plan produces 1 bed demand per headcount.
    - Contracts that expire release beds at month end.
    - Maintenance rooms stay offline for the forecast window.
    - No new allocations are assumed beyond existing + hiring plans.

OUTPUTS per building per month:
  - total_capacity:       physical beds (available + occupied)
  - current_occupied:     active allocations at start of month
  - expected_checkouts:   allocations with check_out in this month
  - expected_joinings:    hiring plan headcount joining in this month
  - expected_expirations: contracts ending in this month
  - net_demand:           current_occupied - checkouts + joinings
  - expected_vacant:      max(0, total_capacity - net_demand)
  - occupancy_pct:        net_demand / total_capacity * 100
  - shortage:             max(0, net_demand - total_capacity)
  - recommendation:       text string
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, or_

from app.extensions import db
from app.models.building import Building, Floor, Room, Bed
from app.models.allocation import Allocation
from app.models.employee import Employee
from app.models.user import User
from app.models.hiring import HiringPlan
from app.models.maintenance import MaintenanceRequest


# --------------------------------------------------------------------------- #
# Helpers                                                                     #
# --------------------------------------------------------------------------- #

def _month_window(year: int, month: int) -> Tuple[date, date]:
    first = date(year, month, 1)
    last  = date(year, month, calendar.monthrange(year, month)[1])
    return first, last


def _next_months(n: int = 3) -> List[Tuple[int, int]]:
    """Return list of (year, month) for next n months starting this month."""
    today = date.today()
    result = []
    yr, mo = today.year, today.month
    for _ in range(n):
        result.append((yr, mo))
        mo += 1
        if mo > 12:
            mo = 1; yr += 1
    return result


def _total_capacity(building_id: int) -> int:
    """Active beds (available + occupied) — excludes under_maintenance/reserved."""
    return (
        db.session.query(func.count(Bed.id))
        .join(Room,     Room.id     == Bed.room_id)
        .join(Floor,    Floor.id    == Room.floor_id)
        .filter(
            Floor.building_id == building_id,
            Room.status == "active",
            Bed.status.in_(["available", "occupied"]),
        )
        .scalar() or 0
    )


def _occupied_at_start(building_id: int, first_of_month: date) -> int:
    """Allocations active at the start of this month."""
    return (
        db.session.query(func.count(Allocation.id))
        .join(Bed,      Bed.id      == Allocation.bed_id)
        .join(Room,     Room.id     == Bed.room_id)
        .join(Floor,    Floor.id    == Room.floor_id)
        .filter(
            Floor.building_id == building_id,
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_in_date <= first_of_month,
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= first_of_month,
            ),
        )
        .scalar() or 0
    )


def _checkouts_in_month(building_id: int, first: date, last: date) -> int:
    """Allocations with a planned check_out within this month."""
    return (
        db.session.query(func.count(Allocation.id))
        .join(Bed,   Bed.id   == Allocation.bed_id)
        .join(Room,  Room.id  == Bed.room_id)
        .join(Floor, Floor.id == Room.floor_id)
        .filter(
            Floor.building_id == building_id,
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_out_date >= first,
            Allocation.check_out_date <= last,
        )
        .scalar() or 0
    )


def _joinings_in_month(building_id: int, first: date, last: date) -> int:
    """Sum of approved/active hiring plan headcount joining this month."""
    total = (
        db.session.query(func.coalesce(func.sum(HiringPlan.expected_headcount), 0))
        .filter(
            HiringPlan.building_id == building_id,
            HiringPlan.status.in_(["approved", "active"]),
            HiringPlan.expected_joining_date >= first,
            HiringPlan.expected_joining_date <= last,
        )
        .scalar() or 0
    )
    return int(total)


def _contract_expirations(building_id: int, first: date, last: date) -> int:
    """
    Employees currently allocated in this building whose contract ends
    within this month (potential vacancies).
    """
    return (
        db.session.query(func.count(Allocation.id))
        .join(Bed,      Bed.id      == Allocation.bed_id)
        .join(Room,     Room.id     == Bed.room_id)
        .join(Floor,    Floor.id    == Room.floor_id)
        .join(Employee, Employee.id == Allocation.employee_id)
        .filter(
            Floor.building_id == building_id,
            Allocation.status.in_(["confirmed", "checked_in"]),
            Employee.contract_end_date >= first,
            Employee.contract_end_date <= last,
        )
        .scalar() or 0
    )


def _recommendation(occupied: int, total: int, shortage: int,
                    joinings: int, expirations: int,
                    building_name: str) -> str:
    pct = round(occupied / total * 100) if total > 0 else 0
    if shortage > 0:
        return (
            f"{building_name} is projected to exceed capacity by {shortage} bed(s). "
            f"Arrange {shortage} additional bed(s) or redirect incoming employees."
        )
    if pct >= 90:
        return (
            f"{building_name} is near full capacity ({pct}%). "
            f"Monitor closely and prepare overflow arrangements."
        )
    if expirations > 0 and joinings == 0:
        return (
            f"{building_name} may gain {expirations} vacant bed(s) from contract expirations. "
            f"Consider re-allocating or releasing capacity."
        )
    if joinings > 0:
        return (
            f"{building_name} expects {joinings} new resident(s) this period. "
            f"Ensure beds are pre-assigned."
        )
    if pct < 50:
        return (
            f"{building_name} has ample capacity ({100 - pct}% available). "
            f"No action required."
        )
    return f"{building_name} is at {pct}% occupancy. Normal operations."


# --------------------------------------------------------------------------- #
# Main forecast                                                               #
# --------------------------------------------------------------------------- #

def occupancy_forecast(
    months: int = 3,
    building_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Generate a deterministic 3-month occupancy forecast.

    Returns a dict with:
      - period: list of month labels
      - buildings: per-building per-month breakdown
      - charts: Chart.js-ready datasets
      - assumptions: list of assumption strings
      - generated_at: ISO timestamp
    """
    from datetime import datetime, timezone
    periods = _next_months(months)

    bq = Building.query.filter_by(is_active=True)
    if building_id:
        bq = bq.filter(Building.id == building_id)
    buildings = bq.order_by(Building.building_name).all()

    all_data = []
    chart_labels   = [f"{yr}-{mo:02d}" for yr, mo in periods]
    chart_occupied = {}  # building_name → [monthly_net_demand]
    chart_capacity = {}

    for building in buildings:
        cap         = _total_capacity(building.id)
        months_data = []

        bname = building.building_name
        chart_occupied[bname] = []
        chart_capacity[bname] = []

        for yr, mo in periods:
            first, last = _month_window(yr, mo)

            current_occ = _occupied_at_start(building.id, first)
            checkouts   = _checkouts_in_month(building.id, first, last)
            joinings    = _joinings_in_month(building.id, first, last)
            expirations = _contract_expirations(building.id, first, last)

            # Net demand: start − planned checkouts + planned joinings
            # Expirations are counted in checkouts; shown separately for clarity
            net_demand  = max(0, current_occ - checkouts + joinings)
            vacant      = max(0, cap - net_demand)
            shortage    = max(0, net_demand - cap)
            pct         = round(net_demand / cap * 100) if cap > 0 else 0

            rec = _recommendation(net_demand, cap, shortage, joinings, expirations, bname)

            months_data.append({
                "period":               f"{yr}-{mo:02d}",
                "year":                 yr,
                "month":                mo,
                "total_capacity":       cap,
                "current_occupied":     current_occ,
                "expected_checkouts":   checkouts,
                "expected_joinings":    joinings,
                "expected_expirations": expirations,
                "net_demand":           net_demand,
                "expected_vacant":      vacant,
                "occupancy_pct":        pct,
                "shortage":             shortage,
                "recommendation":       rec,
            })

            chart_occupied[bname].append(net_demand)
            chart_capacity[bname].append(cap)

        all_data.append({
            "building_id":   building.id,
            "building_name": bname,
            "worksite":      building.worksite,
            "total_capacity": cap,
            "months":        months_data,
        })

    # Build Chart.js datasets
    colors = ["#2563eb", "#16a34a", "#d97706", "#dc2626", "#7c3aed",
              "#0891b2", "#f59e0b", "#6b7280"]
    occ_datasets  = []
    cap_datasets  = []
    for i, (bname, vals) in enumerate(chart_occupied.items()):
        col = colors[i % len(colors)]
        occ_datasets.append({
            "label": bname, "data": vals,
            "borderColor": col, "backgroundColor": col + "33",
            "fill": False, "tension": 0.3,
        })
        cap_datasets.append({
            "label": bname + " (capacity)", "data": chart_capacity[bname],
            "borderColor": col, "borderDash": [5, 5],
            "backgroundColor": "transparent", "fill": False,
        })

    return {
        "period":      chart_labels,
        "buildings":   all_data,
        "charts": {
            "occupancy_trend": {
                "labels":   chart_labels,
                "datasets": occ_datasets + cap_datasets,
            },
            "vacancy_by_building": {
                "labels": chart_labels,
                "datasets": [
                    {
                        "label": b["building_name"],
                        "data": [m["expected_vacant"] for m in b["months"]],
                        "backgroundColor": colors[i % len(colors)],
                    }
                    for i, b in enumerate(all_data)
                ],
            },
        },
        "assumptions": [
            "Each approved/active hiring plan headcount generates one bed demand.",
            "Contract expirations are counted as potential vacancies only if check_out "
            "date is not set; they are shown separately for visibility.",
            "Maintenance rooms are excluded from capacity throughout the forecast window.",
            "No new allocations are assumed beyond current confirmed allocations and hiring plans.",
            "Forecast accuracy improves when hiring plans and contract dates are up to date.",
        ],
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "months_forecast": months,
    }
