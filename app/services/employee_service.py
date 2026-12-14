"""
dwellora — Employee service (Phase 6).

Business logic for employee and resident profile management.

Roles:
  admin   — full CRUD, deactivate, audit log access
  manager — read directory, view profiles, upcoming expirations
  resident — view own profile only

An employee record does NOT require an active allocation to exist.
"""

from __future__ import annotations

from datetime import date, datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_, func, or_

from app.extensions import db
from app.models.employee import Employee
from app.models.user import User
from app.models.allocation import Allocation
from app.models.building import Bed, Room, Floor, Building


# --------------------------------------------------------------------------- #
# Serializers                                                                  #
# --------------------------------------------------------------------------- #

def _serialize_employee(e: Employee, include_sensitive: bool = False) -> Dict[str, Any]:
    """
    Return a dict representation of an Employee.

    When include_sensitive=False, visa/ID expiry and phone are omitted.
    Admin always passes True; managers and residents get False for other employees.
    """
    data: Dict[str, Any] = {
        "id":                  e.id,
        "employee_code":       e.employee_code,
        "full_name":           e.full_name,
        "gender":              e.gender,
        "department":          e.department,
        "designation":         e.designation,
        "nationality":         e.nationality,
        "worksite":            e.worksite,
        "shift_timing":        e.shift_timing,
        "contract_start_date": str(e.contract_start_date) if e.contract_start_date else None,
        "contract_end_date":   str(e.contract_end_date)   if e.contract_end_date   else None,
        "is_active":           e.user.is_active if e.user else True,
        "user_id":             e.user_id,
        "email":               e.user.email if e.user else None,
        "contract_status":     _contract_status(e),
    }
    if include_sensitive:
        data["phone"]           = e.phone
        data["visa_expiry_date"]= str(e.visa_expiry_date) if e.visa_expiry_date else None
        data["id_expiry_date"]  = str(e.id_expiry_date)   if e.id_expiry_date   else None
    return data


def _contract_status(e: Employee) -> str:
    """active | expiring_soon | expired | no_contract"""
    if not e.contract_end_date:
        return "no_contract"
    today = date.today()
    if e.contract_end_date < today:
        return "expired"
    if e.contract_end_date <= today + timedelta(days=30):
        return "expiring_soon"
    return "active"


def _serialize_allocation_summary(alloc: Allocation) -> Dict[str, Any]:
    """Compact summary of an allocation for history lists."""
    bed   = alloc.bed
    room  = bed.room  if bed  else None
    floor = room.floor if room else None
    bldg  = floor.building if floor else None
    return {
        "id":             alloc.id,
        "status":         alloc.status,
        "check_in_date":  str(alloc.check_in_date),
        "check_out_date": str(alloc.check_out_date) if alloc.check_out_date else None,
        "actual_check_in":  alloc.actual_check_in.isoformat()  if alloc.actual_check_in  else None,
        "actual_check_out": alloc.actual_check_out.isoformat() if alloc.actual_check_out else None,
        "building_name":  bldg.building_name  if bldg  else None,
        "floor_name":     (floor.floor_name or f"Floor {floor.floor_number}") if floor else None,
        "room_number":    room.room_number    if room  else None,
        "room_type":      room.room_type      if room  else None,
        "monthly_rent":   str(room.monthly_rent) if (room and room.monthly_rent is not None) else None,
        "bed_number":     bed.bed_number      if bed   else None,
        "created_at":     alloc.created_at.isoformat() if alloc.created_at else None,
    }


def _paginate(query, page: int, per_page: int) -> Tuple[List, Dict]:
    total  = query.count()
    items  = query.offset((page - 1) * per_page).limit(per_page).all()
    pages  = max(1, (total + per_page - 1) // per_page)
    return items, {
        "page": page, "per_page": per_page, "total": total,
        "pages": pages, "has_next": page < pages, "has_prev": page > 1,
    }


# --------------------------------------------------------------------------- #
# Directory listing                                                            #
# --------------------------------------------------------------------------- #

def list_employees(
    page: int = 1,
    per_page: int = 20,
    search: Optional[str] = None,
    department: Optional[str] = None,
    nationality: Optional[str] = None,
    gender: Optional[str] = None,
    contract_status: Optional[str] = None,
    worksite: Optional[str] = None,
    sort_by: str = "full_name",
    sort_dir: str = "asc",
    include_sensitive: bool = False,
    is_active: Optional[bool] = None,
) -> Tuple[List[Dict], Dict]:
    """
    Paginated, filtered, sortable employee directory.

    contract_status filter: active | expiring_soon | expired | no_contract
    sort_by: full_name | employee_code | department | contract_end_date
    """
    q = Employee.query.join(User, User.id == Employee.user_id)

    # ---- Filters ----
    if search:
        term = f"%{search}%"
        q = q.filter(or_(
            Employee.full_name.ilike(term),
            Employee.employee_code.ilike(term),
            Employee.department.ilike(term),
            Employee.designation.ilike(term),
            User.email.ilike(term),
        ))
    if department:
        q = q.filter(Employee.department.ilike(f"%{department}%"))
    if nationality:
        q = q.filter(Employee.nationality.ilike(f"%{nationality}%"))
    if gender:
        q = q.filter(Employee.gender == gender)
    if worksite:
        q = q.filter(Employee.worksite.ilike(f"%{worksite}%"))
    if is_active is not None:
        q = q.filter(User.is_active == is_active)

    # Contract status filter — applied in Python after query
    # (SQL date arithmetic differs by DB; keep it here for portability)
    today = date.today()
    if contract_status == "expired":
        q = q.filter(Employee.contract_end_date < today)
    elif contract_status == "expiring_soon":
        q = q.filter(
            Employee.contract_end_date >= today,
            Employee.contract_end_date <= today + timedelta(days=30),
        )
    elif contract_status == "active":
        q = q.filter(
            or_(
                Employee.contract_end_date.is_(None),
                Employee.contract_end_date > today + timedelta(days=30),
            )
        )
    elif contract_status == "no_contract":
        q = q.filter(Employee.contract_end_date.is_(None))

    # ---- Sort ----
    sort_col_map = {
        "full_name":          Employee.full_name,
        "employee_code":      Employee.employee_code,
        "department":         Employee.department,
        "contract_end_date":  Employee.contract_end_date,
    }
    col = sort_col_map.get(sort_by, Employee.full_name)
    q   = q.order_by(col.desc() if sort_dir == "desc" else col.asc())

    items, meta = _paginate(q, page, per_page)
    return [_serialize_employee(e, include_sensitive) for e in items], meta


# --------------------------------------------------------------------------- #
# Single employee                                                              #
# --------------------------------------------------------------------------- #

def get_employee(employee_id: int, include_sensitive: bool = False) -> Dict:
    e = db.session.get(Employee, employee_id)
    if e is None:
        raise ValueError(f"Employee {employee_id} not found.")
    return _serialize_employee(e, include_sensitive)


def get_employee_by_user_id(user_id: int, include_sensitive: bool = True) -> Optional[Dict]:
    e = Employee.query.filter_by(user_id=user_id).first()
    if e is None:
        return None
    return _serialize_employee(e, include_sensitive)


# --------------------------------------------------------------------------- #
# Create                                                                       #
# --------------------------------------------------------------------------- #

def create_employee(data: Dict) -> Dict:
    """
    Create an Employee and optionally a linked User account.

    If data contains 'email' + 'password', a new resident User is created.
    If data contains 'user_id', that existing User is linked.

    Raises ValueError on validation failures or duplicates.
    """
    # Validate required fields
    code      = (data.get("employee_code") or "").strip()
    full_name = (data.get("full_name") or "").strip()
    gender    = data.get("gender", "").strip()

    if not code:
        raise ValueError("employee_code is required.")
    if len(code) > 30:
        raise ValueError("employee_code must be 30 characters or fewer.")
    if not full_name:
        raise ValueError("full_name is required.")
    if gender not in ("male", "female"):
        raise ValueError("gender must be 'male' or 'female'.")

    # Duplicate code check
    existing = Employee.query.filter(
        func.lower(Employee.employee_code) == code.lower()
    ).first()
    if existing:
        raise ValueError(f"Employee code '{code}' is already in use.")

    # Contract date validation
    csd = data.get("contract_start_date")
    ced = data.get("contract_end_date")
    if csd and ced and ced < csd:
        raise ValueError("contract_end_date must not precede contract_start_date.")

    # Expiry date validation
    for field in ("visa_expiry_date", "id_expiry_date"):
        val = data.get(field)
        if val and not isinstance(val, date):
            raise ValueError(f"{field} must be a valid date.")

    # Resolve or create User
    user_id = data.get("user_id")
    if not user_id:
        email    = (data.get("email") or "").strip().lower()
        password = data.get("password", "")
        if not email or "@" not in email:
            raise ValueError("A valid email address is required.")
        if User.query.filter_by(email=email).first():
            raise ValueError(f"A user with email '{email}' already exists.")
        user = User(full_name=full_name, email=email, role="resident")
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        user_id = user.id
    else:
        user = db.session.get(User, user_id)
        if user is None:
            raise ValueError(f"User {user_id} not found.")
        if Employee.query.filter_by(user_id=user_id).first():
            raise ValueError(f"User {user_id} already has an employee record.")

    e = Employee(
        user_id              = user_id,
        employee_code        = code,
        full_name            = full_name,
        phone                = data.get("phone"),
        gender               = gender,
        nationality          = data.get("nationality"),
        department           = data.get("department"),
        designation          = data.get("designation"),
        worksite             = data.get("worksite"),
        shift_timing         = data.get("shift_timing"),
        contract_start_date  = data.get("contract_start_date"),
        contract_end_date    = data.get("contract_end_date"),
        visa_expiry_date     = data.get("visa_expiry_date"),
        id_expiry_date       = data.get("id_expiry_date"),
    )
    db.session.add(e)
    db.session.commit()
    return _serialize_employee(e, include_sensitive=True)


# --------------------------------------------------------------------------- #
# Update                                                                       #
# --------------------------------------------------------------------------- #

def update_employee(employee_id: int, data: Dict) -> Dict:
    """
    Update allowed fields on an employee.

    employee_code uniqueness is re-checked when it changes.
    Raises ValueError on validation failures.
    """
    e = db.session.get(Employee, employee_id)
    if e is None:
        raise ValueError(f"Employee {employee_id} not found.")

    if "employee_code" in data and data["employee_code"] is not None:
        new_code = data["employee_code"].strip()
        collision = Employee.query.filter(
            func.lower(Employee.employee_code) == new_code.lower(),
            Employee.id != employee_id,
        ).first()
        if collision:
            raise ValueError(f"Employee code '{new_code}' is already in use.")
        e.employee_code = new_code

    if "gender" in data and data["gender"] not in ("male", "female"):
        raise ValueError("gender must be 'male' or 'female'.")

    # Contract date cross-validation
    csd = data.get("contract_start_date", e.contract_start_date)
    ced = data.get("contract_end_date",   e.contract_end_date)
    if csd and ced and ced < csd:
        raise ValueError("contract_end_date must not precede contract_start_date.")

    mutable = (
        "full_name", "phone", "gender", "nationality",
        "department", "designation", "worksite", "shift_timing",
        "contract_start_date", "contract_end_date",
        "visa_expiry_date", "id_expiry_date",
    )
    for field in mutable:
        if field in data and data[field] is not None:
            setattr(e, field, data[field])

    # Sync user full_name if changed
    if "full_name" in data and data["full_name"] and e.user:
        e.user.full_name = data["full_name"]

    db.session.commit()
    return _serialize_employee(e, include_sensitive=True)


# --------------------------------------------------------------------------- #
# Deactivate                                                                   #
# --------------------------------------------------------------------------- #

def deactivate_employee(employee_id: int) -> Dict:
    """
    Deactivate the User account linked to this employee.

    Does NOT cancel allocations — caller decides.
    Raises ValueError if already inactive.
    """
    e = db.session.get(Employee, employee_id)
    if e is None:
        raise ValueError(f"Employee {employee_id} not found.")
    if e.user is None:
        raise ValueError(f"Employee {employee_id} has no linked user account.")
    if not e.user.is_active:
        raise ValueError(f"Employee {employee_id} is already inactive.")
    e.user.is_active = False
    db.session.commit()
    return _serialize_employee(e, include_sensitive=True)


def reactivate_employee(employee_id: int) -> Dict:
    """Reactivate a deactivated employee's user account."""
    e = db.session.get(Employee, employee_id)
    if e is None:
        raise ValueError(f"Employee {employee_id} not found.")
    if e.user is None:
        raise ValueError(f"Employee {employee_id} has no linked user account.")
    e.user.is_active = True
    db.session.commit()
    return _serialize_employee(e, include_sensitive=True)


# --------------------------------------------------------------------------- #
# Accommodation history                                                        #
# --------------------------------------------------------------------------- #

def get_accommodation_history(
    employee_id: int,
    page: int = 1,
    per_page: int = 20,
) -> Tuple[List[Dict], Dict]:
    """Return paginated allocation history for an employee."""
    e = db.session.get(Employee, employee_id)
    if e is None:
        raise ValueError(f"Employee {employee_id} not found.")

    q = (
        Allocation.query
        .filter_by(employee_id=employee_id)
        .order_by(Allocation.check_in_date.desc())
    )
    items, meta = _paginate(q, page, per_page)
    return [_serialize_allocation_summary(a) for a in items], meta


def get_active_allocation(employee_id: int) -> Optional[Dict]:
    """Return the current or upcoming active allocation for an employee, or None."""
    from app.services.allocation_service import _find_active_allocation_obj

    alloc = _find_active_allocation_obj(employee_id)
    return _serialize_allocation_summary(alloc) if alloc else None


# --------------------------------------------------------------------------- #
# Upcoming expirations                                                         #
# --------------------------------------------------------------------------- #

def expiring_contracts(days_ahead: int = 30) -> List[Dict]:
    """
    Return employees whose contract ends within *days_ahead* days.
    """
    today    = date.today()
    deadline = today + timedelta(days=days_ahead)
    q = (
        Employee.query
        .join(User)
        .filter(
            User.is_active == True,       # noqa: E712
            Employee.contract_end_date >= today,
            Employee.contract_end_date <= deadline,
        )
        .order_by(Employee.contract_end_date.asc())
    )
    return [_serialize_employee(e) for e in q.all()]


def expiring_visas(days_ahead: int = 60) -> List[Dict]:
    """Return employees whose visa expires within *days_ahead* days."""
    today    = date.today()
    deadline = today + timedelta(days=days_ahead)
    q = (
        Employee.query
        .join(User)
        .filter(
            User.is_active == True,       # noqa: E712
            Employee.visa_expiry_date >= today,
            Employee.visa_expiry_date <= deadline,
        )
        .order_by(Employee.visa_expiry_date.asc())
    )
    return [_serialize_employee(e, include_sensitive=True) for e in q.all()]


# --------------------------------------------------------------------------- #
# Distinct filter values (for dropdowns)                                      #
# --------------------------------------------------------------------------- #

def distinct_departments() -> List[str]:
    rows = db.session.query(Employee.department).filter(
        Employee.department.isnot(None)
    ).distinct().order_by(Employee.department).all()
    return [r[0] for r in rows]


def distinct_nationalities() -> List[str]:
    rows = db.session.query(Employee.nationality).filter(
        Employee.nationality.isnot(None)
    ).distinct().order_by(Employee.nationality).all()
    return [r[0] for r in rows]


def distinct_worksites() -> List[str]:
    rows = db.session.query(Employee.worksite).filter(
        Employee.worksite.isnot(None)
    ).distinct().order_by(Employee.worksite).all()
    return [r[0] for r in rows]


# --------------------------------------------------------------------------- #
# Unallocated employee search (for allocation modal)                          #
# --------------------------------------------------------------------------- #

def search_unallocated_employees(
    search: Optional[str] = None,
    per_page: int = 10,
    check_in: Optional[date] = None,
    check_out: Optional[date] = None,
) -> List[Dict[str, Any]]:
    """
    Return employees who do NOT have an overlapping active allocation
    for [check_in, check_out) (or today if no check_in is provided).
    Used by the allocation modal to show allocatable employees.
    """
    today = date.today()

    if check_in is not None:
        overlap_filter = [
            Allocation.status.in_(["confirmed", "checked_in"]),
            Allocation.check_in_date < (check_out or date(9999, 12, 31)),
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date > check_in,
            ),
        ]
    else:
        overlap_filter = [
            Allocation.status.in_(["confirmed", "checked_in"]),
            or_(
                Allocation.check_out_date.is_(None),
                Allocation.check_out_date >= today,
            ),
        ]

    active_alloc_emp_ids = (
        db.session.query(Allocation.employee_id)
        .filter(*overlap_filter)
        .subquery()
    )

    q = (
        Employee.query
        .join(User, User.id == Employee.user_id)
        .filter(
            User.is_active == True,                              # noqa: E712
            ~Employee.id.in_(db.session.query(active_alloc_emp_ids.c.employee_id)),
        )
    )

    if search:
        term = f"%{search}%"
        q = q.filter(
            or_(
                Employee.full_name.ilike(term),
                Employee.employee_code.ilike(term),
                Employee.department.ilike(term),
                User.email.ilike(term),
            )
        )

    employees = q.order_by(Employee.full_name).limit(per_page).all()
    return [
        {
            "id":            e.id,
            "employee_code": e.employee_code,
            "full_name":     e.full_name,
            "department":    e.department,
            "email":         e.user.email if e.user else None,
        }
        for e in employees
    ]
