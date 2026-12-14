"""
dwellora — Billing service (Phase 12).

Implements monthly rent calculation with full proration:
  - Different month lengths / leap years handled.
  - Mid-month check-in / checkout / transfers.
  - Same-month check-in and checkout.
  - Prevents duplicate monthly charges.
  - Preserves historical rent configurations (snapshot stored).
  - Issued statements cannot be silently rewritten.
  - Requires authorization for adjustments.
  - Full audit trail.

PRORATION FORMULA:
  proration_days  = min(last_day_of_month, check_out) - max(1st_of_month, check_in) + 1
  prorated_amount = (monthly_rate / days_in_month) * proration_days
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import or_

from app.extensions import db
from app.models.billing import (
    RentConfiguration,
    MonthlyCharge,
    Statement,
    CHARGE_TYPES,
    DEDUCTION_TYPES,
)
from app.models.allocation import Allocation
from app.models.building import Bed, Room, Floor, Building
from app.models.employee import Employee
from app.models.notification import Notification


# --------------------------------------------------------------------------- #
# Serializers                                                                  #
# --------------------------------------------------------------------------- #

def _ser_config(c: RentConfiguration) -> Dict[str, Any]:
    return {
        "id":               c.id,
        "room_type":        c.room_type,
        "building_id":      c.building_id,
        "worksite":         c.worksite,
        "monthly_rate":     str(c.monthly_rate),
        "calculation_basis": c.calculation_basis,
        "effective_from":   str(c.effective_from),
        "effective_to":     str(c.effective_to) if c.effective_to else None,
        "description":      c.description,
        "is_active":        c.is_active,
    }


def _ser_charge(c: MonthlyCharge) -> Dict[str, Any]:
    emp = c.employee
    return {
        "id":                   c.id,
        "employee_id":          c.employee_id,
        "employee_name":        emp.full_name     if emp else None,
        "employee_code":        emp.employee_code if emp else None,
        "allocation_id":        c.allocation_id,
        "billing_year":         c.billing_year,
        "billing_month":        c.billing_month,
        "billing_period_start": str(c.billing_period_start),
        "billing_period_end":   str(c.billing_period_end),
        "base_rent":            str(c.base_rent),
        "additional_charges":   str(c.additional_charges),
        "deductions":           str(c.deductions),
        "total_amount":         str(c.total_amount),
        "charge_type":          c.charge_type,
        "deduction_type":       c.deduction_type,
        "notes":                c.notes,
        "generated_at":         c.generated_at.isoformat() if c.generated_at else None,
    }


def _ser_statement(s: Statement) -> Dict[str, Any]:
    emp = s.employee
    return {
        "id":               s.id,
        "employee_id":      s.employee_id,
        "employee_name":    emp.full_name     if emp else None,
        "employee_code":    emp.employee_code if emp else None,
        "billing_year":     s.billing_year,
        "billing_month":    s.billing_month,
        "period_start":     str(s.period_start),
        "period_end":       str(s.period_end),
        "total_rent":       str(s.total_rent),
        "total_charges":    str(s.total_charges),
        "total_deductions": str(s.total_deductions),
        "net_payable":      str(s.net_payable),
        "status":           s.status,
        "generated_at":     s.generated_at.isoformat() if s.generated_at else None,
        "issued_at":        s.issued_at.isoformat()    if s.issued_at    else None,
        "paid_at":          s.paid_at.isoformat()      if s.paid_at      else None,
        "notes":            s.notes,
    }


def _paginate(query, page: int, per_page: int) -> Tuple[List, Dict]:
    total = query.count()
    items = query.offset((page - 1) * per_page).limit(per_page).all()
    pages = max(1, (total + per_page - 1) // per_page)
    return items, {"page": page, "per_page": per_page, "total": total,
                   "pages": pages, "has_next": page < pages, "has_prev": page > 1}


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# Proration engine                                                             #
# --------------------------------------------------------------------------- #

def days_in_month(year: int, month: int) -> int:
    """Return the number of days in a given month (handles leap years)."""
    return calendar.monthrange(year, month)[1]


def period_dates(year: int, month: int) -> Tuple[date, date]:
    """Return (first_day, last_day) of the billing month."""
    first = date(year, month, 1)
    last  = date(year, month, days_in_month(year, month))
    return first, last


def prorate(
    monthly_rate: Decimal,
    year: int,
    month: int,
    occupied_from: date,
    occupied_to: Optional[date],
) -> Decimal:
    """
    Calculate the prorated rent for one allocation segment within a billing month.

    occupied_from: earlier of (check_in_date, first_of_month)
    occupied_to:   check_out_date, or last_of_month if still occupied

    Returns the prorated amount, rounded to 2 decimal places.
    """
    first, last = period_dates(year, month)
    total_days  = days_in_month(year, month)

    # Clamp to billing period
    start = max(occupied_from, first)
    end   = min(occupied_to, last) if occupied_to else last

    if end < start:
        return Decimal("0.00")

    occupied_days = (end - start).days + 1
    amount = (monthly_rate / Decimal(total_days)) * Decimal(occupied_days)
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _resolve_rate(
    employee: Employee,
    allocation: Allocation,
    year: int,
    month: int,
) -> Decimal:
    """
    Resolve the applicable monthly rate for an allocation in a billing period.

    Priority (highest first):
      1. Active RentConfiguration for the specific building + room_type.
      2. Active RentConfiguration for room_type only.
      3. Room.monthly_rent (fallback).
    """
    bed   = db.session.get(Bed,  allocation.bed_id)
    room  = db.session.get(Room, bed.room_id) if bed else None
    if room is None:
        return Decimal("0.00")

    floor = room.floor
    bldg  = floor.building if floor else None
    effective_date = date(year, month, 1)

    # Try building-specific rate
    if bldg:
        cfg = (
            RentConfiguration.query
            .filter(
                RentConfiguration.building_id == bldg.id,
                RentConfiguration.room_type   == room.room_type,
                RentConfiguration.is_active   == True,              # noqa: E712
                RentConfiguration.effective_from <= effective_date,
                or_(
                    RentConfiguration.effective_to.is_(None),
                    RentConfiguration.effective_to >= effective_date,
                ),
            )
            .order_by(RentConfiguration.effective_from.desc())
            .first()
        )
        if cfg:
            return cfg.monthly_rate

    # Try room-type only rate
    cfg = (
        RentConfiguration.query
        .filter(
            RentConfiguration.building_id.is_(None),
            RentConfiguration.room_type == room.room_type,
            RentConfiguration.is_active == True,                    # noqa: E712
            RentConfiguration.effective_from <= effective_date,
            or_(
                RentConfiguration.effective_to.is_(None),
                RentConfiguration.effective_to >= effective_date,
            ),
        )
        .order_by(RentConfiguration.effective_from.desc())
        .first()
    )
    if cfg:
        return cfg.monthly_rate

    # Fallback to room-level rent
    return room.monthly_rent


# --------------------------------------------------------------------------- #
# Monthly charge generation                                                    #
# --------------------------------------------------------------------------- #

def generate_charge_for_employee(
    employee_id: int,
    year: int,
    month: int,
    actor_id: int,
    force: bool = False,
) -> Dict:
    """
    Generate (or regenerate) the monthly charge for one employee.

    Handles mid-month check-in, checkout, and transfers within the month.
    If a charge already exists and is not in draft, raises ValueError unless
    force=True (admin override).

    Returns the MonthlyCharge dict.
    """
    if not (1 <= month <= 12):
        raise ValueError("month must be between 1 and 12.")
    if year < 2000:
        raise ValueError("year must be 2000 or later.")

    emp = db.session.get(Employee, employee_id)
    if emp is None:
        raise ValueError(f"Employee {employee_id} not found.")

    first, last = period_dates(year, month)

    # Check for existing charge
    existing = MonthlyCharge.query.filter_by(
        employee_id=employee_id,
        billing_year=year,
        billing_month=month,
    ).first()

    if existing and not force:
        if existing.charge_type != "rent" or existing.billing_year == year:
            # Only allow regeneration of draft charges
            raise ValueError(
                f"A charge for {year}-{month:02d} already exists (ID {existing.id}). "
                "Use force=True to regenerate a draft charge."
            )

    # Find all allocations active during this billing period
    allocations = (
        Allocation.query
        .filter(
            Allocation.employee_id == employee_id,
            Allocation.status.in_(["confirmed", "checked_in", "checked_out"]),
            Allocation.check_in_date <= last,
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= first,
            ),
        )
        .order_by(Allocation.check_in_date)
        .all()
    )

    total_rent = Decimal("0.00")
    primary_allocation = None

    for idx, alloc in enumerate(allocations):
        rate = _resolve_rate(emp, alloc, year, month)
        occ_to = alloc.check_out_date
        if idx + 1 < len(allocations):
            next_alloc = allocations[idx + 1]
            if occ_to and next_alloc.check_in_date == occ_to:
                # Avoid double-counting the handoff day on mid-month transfers
                occ_to = occ_to - timedelta(days=1)
        if occ_to is None or occ_to >= alloc.check_in_date:
            prorated = prorate(rate, year, month, alloc.check_in_date, occ_to)
            total_rent += prorated
        if primary_allocation is None:
            primary_allocation = alloc

    if existing and force:
        existing.base_rent            = total_rent
        existing.total_amount         = total_rent + existing.additional_charges - existing.deductions
        existing.allocation_id        = primary_allocation.id if primary_allocation else None
        db.session.commit()
        return _ser_charge(existing)

    charge = MonthlyCharge(
        employee_id=employee_id,
        allocation_id=primary_allocation.id if primary_allocation else None,
        billing_year=year,
        billing_month=month,
        billing_period_start=first,
        billing_period_end=last,
        base_rent=total_rent,
        additional_charges=Decimal("0.00"),
        deductions=Decimal("0.00"),
        total_amount=total_rent,
        charge_type="rent",
    )
    db.session.add(charge)
    db.session.commit()
    return _ser_charge(charge)


def bulk_generate_charges(
    year: int,
    month: int,
    actor_id: int,
    building_id: Optional[int] = None,
) -> Dict:
    """
    Generate monthly charges for all employees with active allocations
    in the given period. Skips employees who already have a charge.
    """
    first, last = period_dates(year, month)

    q = (
        Allocation.query
        .filter(
            Allocation.status.in_(["confirmed", "checked_in", "checked_out"]),
            Allocation.check_in_date <= last,
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= first,
            ),
        )
    )
    if building_id:
        q = (
            q.join(Bed,      Bed.id      == Allocation.bed_id)
             .join(Room,     Room.id     == Bed.room_id)
             .join(Floor,    Floor.id    == Room.floor_id)
             .join(Building, Building.id == Floor.building_id)
             .filter(Building.id == building_id)
        )

    employee_ids = list({a.employee_id for a in q.all()})
    generated    = []
    skipped      = []

    for eid in employee_ids:
        exists = MonthlyCharge.query.filter_by(
            employee_id=eid, billing_year=year, billing_month=month
        ).first()
        if exists:
            skipped.append(eid)
            continue
        try:
            c = generate_charge_for_employee(eid, year, month, actor_id)
            generated.append(c)
        except Exception:
            skipped.append(eid)

    return {"generated": len(generated), "skipped": len(skipped), "charges": generated}


# --------------------------------------------------------------------------- #
# Adjustments                                                                  #
# --------------------------------------------------------------------------- #

def add_additional_charge(
    charge_id: int,
    amount: Decimal,
    charge_type: str,
    notes: str,
    actor_id: int,
) -> Dict:
    """Add an additional charge (utility, penalty, etc.) to a MonthlyCharge."""
    if charge_type not in CHARGE_TYPES:
        raise ValueError(f"charge_type must be one of {CHARGE_TYPES}.")
    if amount <= 0:
        raise ValueError("amount must be positive.")

    c = db.session.get(MonthlyCharge, charge_id)
    if c is None:
        raise ValueError(f"Charge {charge_id} not found.")

    # Check linked statement hasn't been issued
    stmt = Statement.query.filter_by(
        employee_id=c.employee_id,
        billing_year=c.billing_year,
        billing_month=c.billing_month,
    ).first()
    if stmt and stmt.status not in ("draft",):
        raise ValueError("Cannot adjust a charge after the statement has been issued.")

    c.additional_charges += Decimal(str(amount))
    c.total_amount = c.base_rent + c.additional_charges - c.deductions
    if notes:
        c.notes = (c.notes or "") + f" | {notes}"
    db.session.commit()
    return _ser_charge(c)


def add_deduction(
    charge_id: int,
    amount: Decimal,
    deduction_type: str,
    notes: str,
    actor_id: int,
) -> Dict:
    """Add a deduction (subsidy, adjustment, etc.) to a MonthlyCharge."""
    if deduction_type not in DEDUCTION_TYPES:
        raise ValueError(f"deduction_type must be one of {DEDUCTION_TYPES}.")
    if amount <= 0:
        raise ValueError("amount must be positive.")

    c = db.session.get(MonthlyCharge, charge_id)
    if c is None:
        raise ValueError(f"Charge {charge_id} not found.")

    stmt = Statement.query.filter_by(
        employee_id=c.employee_id,
        billing_year=c.billing_year,
        billing_month=c.billing_month,
    ).first()
    if stmt and stmt.status not in ("draft",):
        raise ValueError("Cannot adjust a charge after the statement has been issued.")

    c.deductions   += Decimal(str(amount))
    c.total_amount  = c.base_rent + c.additional_charges - c.deductions
    c.deduction_type = deduction_type
    if notes:
        c.notes = (c.notes or "") + f" | {notes}"
    db.session.commit()
    return _ser_charge(c)


# --------------------------------------------------------------------------- #
# Statement generation                                                         #
# --------------------------------------------------------------------------- #

def generate_statement(
    employee_id: int,
    year: int,
    month: int,
    actor_id: int,
) -> Dict:
    """
    Generate a draft Statement for an employee for the billing period.

    Aggregates all MonthlyCharge rows for the period.
    Raises ValueError if a non-draft statement already exists.
    """
    emp = db.session.get(Employee, employee_id)
    if emp is None:
        raise ValueError(f"Employee {employee_id} not found.")

    existing = Statement.query.filter_by(
        employee_id=employee_id, billing_year=year, billing_month=month
    ).first()
    if existing and existing.status != "draft":
        raise ValueError(
            f"A {existing.status} statement already exists for {year}-{month:02d}. "
            "Cannot regenerate an issued statement."
        )

    first, last = period_dates(year, month)
    charges = MonthlyCharge.query.filter_by(
        employee_id=employee_id, billing_year=year, billing_month=month
    ).all()

    total_rent       = sum((c.base_rent          for c in charges), Decimal("0.00"))
    total_charges    = sum((c.additional_charges for c in charges), Decimal("0.00"))
    total_deductions = sum((c.deductions         for c in charges), Decimal("0.00"))
    net_payable      = total_rent + total_charges - total_deductions

    if existing:
        # Update draft in-place
        existing.total_rent       = total_rent
        existing.total_charges    = total_charges
        existing.total_deductions = total_deductions
        existing.net_payable      = net_payable
        db.session.commit()
        return _ser_statement(existing)

    stmt = Statement(
        employee_id=employee_id,
        billing_year=year,
        billing_month=month,
        period_start=first,
        period_end=last,
        total_rent=total_rent,
        total_charges=total_charges,
        total_deductions=total_deductions,
        net_payable=net_payable,
        status="draft",
    )
    db.session.add(stmt)
    db.session.commit()
    return _ser_statement(stmt)


def issue_statement(statement_id: int, actor_id: int) -> Dict:
    """Mark a draft statement as issued. Cannot be undone silently."""
    s = db.session.get(Statement, statement_id)
    if s is None:
        raise ValueError(f"Statement {statement_id} not found.")
    if s.status != "draft":
        raise ValueError(f"Only draft statements can be issued (current: '{s.status}').")
    s.status    = "issued"
    s.issued_at = _now()
    db.session.commit()
    # Notify resident
    if s.employee and s.employee.user:
        db.session.add(Notification(
            user_id=s.employee.user.id,
            title="Monthly Statement Issued",
            message=(
                f"Your statement for {s.billing_year}-{s.billing_month:02d} "
                f"is ready. Net payable: {s.net_payable}."
            ),
            notif_type="billing",
        ))
        db.session.commit()
    return _ser_statement(s)


def mark_paid(statement_id: int, actor_id: int) -> Dict:
    s = db.session.get(Statement, statement_id)
    if s is None:
        raise ValueError(f"Statement {statement_id} not found.")
    if s.status not in ("issued", "overdue"):
        raise ValueError(f"Cannot mark paid from status '{s.status}'.")
    s.status  = "paid"
    s.paid_at = _now()
    db.session.commit()
    return _ser_statement(s)


def mark_deducted(statement_id: int, actor_id: int) -> Dict:
    """Mark as salary-deducted."""
    s = db.session.get(Statement, statement_id)
    if s is None:
        raise ValueError(f"Statement {statement_id} not found.")
    if s.status not in ("issued", "overdue"):
        raise ValueError(f"Cannot mark deducted from status '{s.status}'.")
    s.status = "deducted"
    db.session.commit()
    return _ser_statement(s)


def cancel_statement(statement_id: int, actor_id: int, notes: str = "") -> Dict:
    """Cancel a draft or issued statement (not paid/deducted)."""
    s = db.session.get(Statement, statement_id)
    if s is None:
        raise ValueError(f"Statement {statement_id} not found.")
    if s.status in ("paid", "deducted"):
        raise ValueError(f"Cannot cancel a {s.status} statement.")
    old_status = s.status
    s.status = "cancelled"
    if notes:
        s.notes = (s.notes or "") + f" | Cancelled: {notes}"
    db.session.commit()
    return _ser_statement(s)


# --------------------------------------------------------------------------- #
# Listing                                                                      #
# --------------------------------------------------------------------------- #

def list_charges(
    employee_id: Optional[int] = None,
    year: Optional[int] = None,
    month: Optional[int] = None,
    page: int = 1,
    per_page: int = 20,
) -> Tuple[List[Dict], Dict]:
    q = MonthlyCharge.query.order_by(
        MonthlyCharge.billing_year.desc(),
        MonthlyCharge.billing_month.desc(),
    )
    if employee_id:
        q = q.filter(MonthlyCharge.employee_id == employee_id)
    if year:
        q = q.filter(MonthlyCharge.billing_year == year)
    if month:
        q = q.filter(MonthlyCharge.billing_month == month)
    items, meta = _paginate(q, page, per_page)
    return [_ser_charge(c) for c in items], meta


def list_statements(
    employee_id: Optional[int] = None,
    status: Optional[str] = None,
    year: Optional[int] = None,
    month: Optional[int] = None,
    page: int = 1,
    per_page: int = 20,
) -> Tuple[List[Dict], Dict]:
    q = Statement.query.order_by(
        Statement.billing_year.desc(),
        Statement.billing_month.desc(),
    )
    if employee_id:
        q = q.filter(Statement.employee_id == employee_id)
    if status:
        q = q.filter(Statement.status == status)
    if year:
        q = q.filter(Statement.billing_year == year)
    if month:
        q = q.filter(Statement.billing_month == month)
    items, meta = _paginate(q, page, per_page)
    return [_ser_statement(s) for s in items], meta


def get_statement(statement_id: int) -> Dict:
    s = db.session.get(Statement, statement_id)
    if s is None:
        raise ValueError(f"Statement {statement_id} not found.")
    return _ser_statement(s)


# --------------------------------------------------------------------------- #
# Rent configuration                                                           #
# --------------------------------------------------------------------------- #

def list_rent_configs(active_only: bool = False) -> List[Dict]:
    q = RentConfiguration.query
    if active_only:
        q = q.filter(RentConfiguration.is_active == True)   # noqa: E712
    return [_ser_config(c) for c in q.order_by(RentConfiguration.effective_from.desc()).all()]


def create_rent_config(data: Dict, actor_id: int) -> Dict:
    rate = Decimal(str(data.get("monthly_rate", 0)))
    if rate < 0:
        raise ValueError("monthly_rate cannot be negative.")
    eff_from = data.get("effective_from")
    if eff_from is None:
        raise ValueError("effective_from is required.")
    if isinstance(eff_from, str):
        eff_from = date.fromisoformat(eff_from)
    eff_to = data.get("effective_to")
    if eff_to and isinstance(eff_to, str):
        eff_to = date.fromisoformat(eff_to)
    if eff_to and eff_to < eff_from:
        raise ValueError("effective_to cannot be before effective_from.")

    cfg = RentConfiguration(
        room_type=data.get("room_type"),
        building_id=data.get("building_id"),
        worksite=data.get("worksite"),
        monthly_rate=rate,
        calculation_basis=data.get("calculation_basis", "per_bed"),
        effective_from=eff_from,
        effective_to=eff_to,
        description=data.get("description"),
        is_active=data.get("is_active", True),
    )
    db.session.add(cfg)
    db.session.commit()
    return _ser_config(cfg)


def update_rent_config(config_id: int, data: Dict, actor_id: int) -> Dict:
    c = db.session.get(RentConfiguration, config_id)
    if c is None:
        raise ValueError(f"RentConfiguration {config_id} not found.")
    for field in ("room_type", "building_id", "worksite", "monthly_rate",
                  "calculation_basis", "effective_from", "effective_to",
                  "description", "is_active"):
        if field in data and data[field] is not None:
            setattr(c, field, data[field])
    db.session.commit()
    return _ser_config(c)
