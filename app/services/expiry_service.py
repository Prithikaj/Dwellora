"""
dwellora — Document expiry alert service (Phase 20).

Reminder intervals (configurable via app config or defaults):
  EXPIRY_REMINDER_DAYS = [30, 15, 7, 0]   (0 = on expiry day)

Each combination of (employee_id, document_field, expiry_date, days_before)
is tracked to prevent duplicate reminders.

Document fields tracked:
  - Employee.visa_expiry_date  → type "visa"
  - Employee.id_expiry_date    → type "id"
  - Employee.contract_end_date → type "contract"
  - Document.expiry_date       → type = document.document_type

APScheduler runs process_expiry_reminders() daily.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import or_

from app.extensions import db
from app.models.employee import Employee
from app.models.document import Document
from app.models.user import User
from app.models.notification import Notification
from app.models.audit import AuditLog


DEFAULT_REMINDER_DAYS = [30, 15, 7, 0]


# --------------------------------------------------------------------------- #
# Deduplication key                                                           #
# --------------------------------------------------------------------------- #

def _reminder_key(employee_id: int, doc_type: str,
                  expiry_date: date, days_before: int) -> str:
    """Unique key for one (employee, document, threshold) combination."""
    raw = f"{employee_id}:{doc_type}:{expiry_date}:{days_before}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _already_sent(employee_id: int, doc_type: str,
                  expiry_date: date, days_before: int) -> bool:
    """Return True if this reminder was already sent (checked via AuditLog)."""
    key = _reminder_key(employee_id, doc_type, expiry_date, days_before)
    return bool(
        AuditLog.query.filter_by(
            action="expiry_reminder",
            entity_type="Employee",
            entity_id=employee_id,
            description=key,
        ).first()
    )


def _mark_sent(employee_id: int, doc_type: str,
               expiry_date: date, days_before: int) -> None:
    key = _reminder_key(employee_id, doc_type, expiry_date, days_before)
    db.session.add(AuditLog(
        entity_type="Employee", entity_id=employee_id,
        action="expiry_reminder", description=key,
        changes=f'{{"doc_type":"{doc_type}","expiry":"{expiry_date}","days_before":{days_before}}}',
    ))


def _send_notification(user_id: int, doc_type: str,
                       expiry_date: date, days_before: int) -> None:
    if days_before == 0:
        title = f"{doc_type.upper()} expired today"
        msg   = f"Your {doc_type} document expired on {expiry_date}. Please renew immediately."
    else:
        title = f"{doc_type.upper()} expiring in {days_before} day(s)"
        msg   = (f"Your {doc_type} document expires on {expiry_date} "
                 f"({days_before} day(s) remaining). Please renew soon.")
    db.session.add(Notification(
        user_id=user_id, title=title, message=msg, notif_type="document",
    ))


# --------------------------------------------------------------------------- #
# Main processing                                                             #
# --------------------------------------------------------------------------- #

def process_expiry_reminders(
    reminder_days: Optional[List[int]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Check all employees for upcoming document expirations and send
    in-app notifications. Skips duplicates.

    Call daily from the scheduler or manually.
    Returns a summary dict.
    """
    reminder_days = reminder_days or DEFAULT_REMINDER_DAYS
    today   = date.today()
    sent    = 0
    skipped = 0

    employees = Employee.query.join(User).filter(User.is_active == True).all()  # noqa: E712

    for emp in employees:
        if not emp.user:
            continue
        user_id = emp.user.id

        # Inline document fields
        inline_docs = []
        if emp.visa_expiry_date:
            inline_docs.append(("visa",     emp.visa_expiry_date))
        if emp.id_expiry_date:
            inline_docs.append(("id",       emp.id_expiry_date))
        if emp.contract_end_date:
            inline_docs.append(("contract", emp.contract_end_date))

        for doc_type, expiry_date in inline_docs:
            days_left = (expiry_date - today).days
            for threshold in reminder_days:
                if days_left == threshold:
                    if _already_sent(emp.id, doc_type, expiry_date, threshold):
                        skipped += 1
                        continue
                    if not dry_run:
                        _send_notification(user_id, doc_type, expiry_date, threshold)
                        _mark_sent(emp.id, doc_type, expiry_date, threshold)
                    sent += 1

        # Document table records
        docs = Document.query.filter_by(employee_id=emp.id).all()
        for doc in docs:
            if not doc.expiry_date:
                continue
            days_left = (doc.expiry_date - today).days
            for threshold in reminder_days:
                if days_left == threshold:
                    dtype = doc.document_type
                    if _already_sent(emp.id, dtype, doc.expiry_date, threshold):
                        skipped += 1
                        continue
                    if not dry_run:
                        _send_notification(user_id, dtype, doc.expiry_date, threshold)
                        _mark_sent(emp.id, dtype, doc.expiry_date, threshold)
                    sent += 1

    if not dry_run:
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()

    return {
        "processed": len(employees),
        "sent":      sent,
        "skipped":   skipped,
        "dry_run":   dry_run,
        "run_date":  str(today),
    }


# --------------------------------------------------------------------------- #
# Query helpers (for UI)                                                      #
# --------------------------------------------------------------------------- #

def _ser_emp_expiry(emp: Employee, doc_type: str, expiry: date) -> Dict:
    today = date.today()
    return {
        "employee_id":   emp.id,
        "employee_code": emp.employee_code,
        "full_name":     emp.full_name,
        "department":    emp.department,
        "document_type": doc_type,
        "expiry_date":   str(expiry),
        "days_left":     (expiry - today).days,
        "status":        "expired" if expiry < today else "expiring",
    }


def list_expiring_documents(
    days_ahead: int = 60,
    doc_type: Optional[str] = None,
    building_id: Optional[int] = None,
    department: Optional[str] = None,
    include_expired: bool = True,
) -> List[Dict]:
    """Return employees with documents expiring within days_ahead (or already expired)."""
    from app.models.building import Building, Floor, Room, Bed
    from app.models.allocation import Allocation
    from sqlalchemy import select

    today    = date.today()
    deadline = today + timedelta(days=days_ahead)

    q = Employee.query.join(User).filter(User.is_active == True)  # noqa
    if department:
        q = q.filter(Employee.department.ilike(f"%{department}%"))

    # Building filter via current allocation
    if building_id:
        active_emp_ids = (
            db.session.query(Employee.id)
            .join(Allocation, Allocation.employee_id == Employee.id)
            .join(Bed,        Bed.id      == Allocation.bed_id)
            .join(Room,       Room.id     == Bed.room_id)
            .join(Floor,      Floor.id    == Room.floor_id)
            .join(Building,   Building.id == Floor.building_id)
            .filter(
                Building.id == building_id,
                Allocation.status.in_(["confirmed", "checked_in"]),
            )
            .subquery()
        )
        q = q.filter(Employee.id.in_(
            db.session.query(active_emp_ids.c.id)
        ))

    employees = q.all()
    results   = []

    for emp in employees:
        inline = []
        if not doc_type or doc_type == "visa":
            if emp.visa_expiry_date:
                d = emp.visa_expiry_date
                if (include_expired and d < today) or (today <= d <= deadline):
                    inline.append(("visa", d))
        if not doc_type or doc_type == "id":
            if emp.id_expiry_date:
                d = emp.id_expiry_date
                if (include_expired and d < today) or (today <= d <= deadline):
                    inline.append(("id", d))
        if not doc_type or doc_type == "contract":
            if emp.contract_end_date:
                d = emp.contract_end_date
                if (include_expired and d < today) or (today <= d <= deadline):
                    inline.append(("contract", d))

        for dtype, expiry in inline:
            results.append(_ser_emp_expiry(emp, dtype, expiry))

        # Document table
        for doc in Document.query.filter_by(employee_id=emp.id).all():
            if not doc.expiry_date:
                continue
            if doc_type and doc.document_type != doc_type:
                continue
            d = doc.expiry_date
            if (include_expired and d < today) or (today <= d <= deadline):
                results.append(_ser_emp_expiry(emp, doc.document_type, d))

    results.sort(key=lambda x: x["days_left"])
    return results
