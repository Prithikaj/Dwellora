"""
dwellora — Excel bulk employee import service (Phase 19).

Workflow:
  1. parse_excel(file) → ParseResult (rows with per-row validation)
  2. confirm_import(rows) → ImportResult (commit valid rows, skip invalid)

Validation per row:
  - Required: employee_code, full_name, email, gender
  - Duplicate employee_code (within file + DB)
  - Duplicate email (within file + DB)
  - Invalid gender
  - Invalid date formats (YYYY-MM-DD or Excel date serial)
  - contract_end before contract_start
  - Invalid email format
  - Max 500 rows per upload
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

import openpyxl

from app.extensions import db
from app.models.employee import Employee
from app.models.user import User


TEMPLATE_HEADERS = [
    "employee_code", "full_name", "email", "phone",
    "department", "designation", "nationality", "gender",
    "worksite", "shift_timing",
    "contract_start_date", "contract_end_date",
    "visa_expiry_date", "id_expiry_date",
]

MAX_ROWS     = 500
DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y"]
VALID_GENDERS = {"male", "female"}
VALID_SHIFTS  = {"morning", "afternoon", "night", "rotating", ""}


def _parse_date(val) -> Optional[date]:
    """Parse a cell value into a date. Handles strings and Excel date serials."""
    if val is None or str(val).strip() == "":
        return None
    if isinstance(val, (date, datetime)):
        return val.date() if isinstance(val, datetime) else val
    s = str(val).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    # Excel serial date
    try:
        n = int(float(s))
        from datetime import timedelta
        base = date(1899, 12, 30)
        return base + timedelta(days=n)
    except (ValueError, OverflowError):
        return None


def _valid_email(email: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email.strip()))


def _row_to_dict(row, headers: List[str]) -> Dict[str, Any]:
    return {h: (cell.value if hasattr(cell, "value") else cell)
            for h, cell in zip(headers, row)}


def _validate_row(
    idx: int, raw: Dict, seen_codes: set, seen_emails: set
) -> Tuple[Optional[Dict], List[str]]:
    """
    Validate one row.
    Returns (clean_dict, errors). If errors, clean_dict is None.
    """
    errors = []

    code  = str(raw.get("employee_code") or "").strip()
    name  = str(raw.get("full_name")     or "").strip()
    email = str(raw.get("email")         or "").strip().lower()
    gender = str(raw.get("gender")       or "").strip().lower()

    if not code:  errors.append("employee_code is required.")
    if not name:  errors.append("full_name is required.")
    if not email: errors.append("email is required.")
    elif not _valid_email(email): errors.append(f"Invalid email: '{email}'.")
    if not gender or gender not in VALID_GENDERS:
        errors.append(f"gender must be 'male' or 'female' (got '{gender}').")

    # Duplicate within file
    if code and code in seen_codes:
        errors.append(f"employee_code '{code}' duplicated within file.")
    if email and email in seen_emails:
        errors.append(f"email '{email}' duplicated within file.")

    # Duplicate in DB
    if code and Employee.query.filter(
        db.func.lower(Employee.employee_code) == code.lower()
    ).first():
        errors.append(f"employee_code '{code}' already exists in database.")
    if email and User.query.filter_by(email=email).first():
        errors.append(f"email '{email}' already exists in database.")

    # Dates
    csd = _parse_date(raw.get("contract_start_date"))
    ced = _parse_date(raw.get("contract_end_date"))
    visa_exp = _parse_date(raw.get("visa_expiry_date"))
    id_exp   = _parse_date(raw.get("id_expiry_date"))

    if raw.get("contract_start_date") and csd is None:
        errors.append("Invalid contract_start_date format.")
    if raw.get("contract_end_date") and ced is None:
        errors.append("Invalid contract_end_date format.")
    if csd and ced and ced < csd:
        errors.append("contract_end_date must not precede contract_start_date.")

    shift = str(raw.get("shift_timing") or "").strip().lower()
    if shift and shift not in VALID_SHIFTS:
        errors.append(f"shift_timing must be one of morning/afternoon/night/rotating (got '{shift}').")

    if errors:
        return None, errors

    seen_codes.add(code)
    seen_emails.add(email)

    return {
        "employee_code":       code,
        "full_name":           name,
        "email":               email,
        "phone":               str(raw.get("phone") or "").strip() or None,
        "department":          str(raw.get("department") or "").strip() or None,
        "designation":         str(raw.get("designation") or "").strip() or None,
        "nationality":         str(raw.get("nationality") or "").strip() or None,
        "gender":              gender,
        "worksite":            str(raw.get("worksite") or "").strip() or None,
        "shift_timing":        shift or None,
        "contract_start_date": csd,
        "contract_end_date":   ced,
        "visa_expiry_date":    visa_exp,
        "id_expiry_date":      id_exp,
    }, []


def parse_excel(file_obj) -> Dict[str, Any]:
    """
    Parse and validate an Excel file.
    Returns {valid_rows, invalid_rows, total, valid_count, invalid_count}.
    """
    try:
        wb = openpyxl.load_workbook(file_obj, read_only=True, data_only=True)
    except Exception as e:
        return {
            "error": f"Cannot read Excel file: {e}",
            "valid_rows": [], "invalid_rows": [], "total": 0,
        }

    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return {"error": "File is empty.", "valid_rows": [], "invalid_rows": [], "total": 0}

    # Detect headers (first row)
    header_row = [str(c or "").strip().lower() for c in rows[0]]
    # Map to our canonical names
    header_map = {h: i for i, h in enumerate(header_row)}
    missing = [h for h in TEMPLATE_HEADERS[:4] if h not in header_map]
    if missing:
        return {
            "error": f"Missing required columns: {', '.join(missing)}",
            "valid_rows": [], "invalid_rows": [], "total": 0,
        }

    data_rows = rows[1:]
    if len(data_rows) > MAX_ROWS:
        return {
            "error": f"File has {len(data_rows)} rows. Maximum allowed is {MAX_ROWS}.",
            "valid_rows": [], "invalid_rows": [], "total": len(data_rows),
        }

    valid_rows:   List[Dict] = []
    invalid_rows: List[Dict] = []
    seen_codes    = set()
    seen_emails   = set()

    for idx, row in enumerate(data_rows, start=2):
        raw = {h: row[header_map[h]] if h in header_map else None
               for h in TEMPLATE_HEADERS}
        clean, errors = _validate_row(idx, raw, seen_codes, seen_emails)
        if errors:
            invalid_rows.append({"row": idx, "data": raw, "errors": errors})
        else:
            valid_rows.append({"row": idx, "data": clean})

    return {
        "valid_rows":    valid_rows,
        "invalid_rows":  invalid_rows,
        "total":         len(data_rows),
        "valid_count":   len(valid_rows),
        "invalid_count": len(invalid_rows),
        "error":         None,
    }


def confirm_import(valid_rows: List[Dict]) -> Dict[str, Any]:
    """
    Import all valid rows within a single transaction.
    On any failure the whole import is rolled back.
    """
    imported = []
    try:
        for entry in valid_rows:
            d = entry["data"]
            u = User(full_name=d["full_name"], email=d["email"], role="resident")
            u.set_password("ChangeMe@1234!")   # temporary password
            db.session.add(u)
            db.session.flush()

            e = Employee(
                user_id=u.id,
                employee_code=d["employee_code"],
                full_name=d["full_name"],
                phone=d.get("phone"),
                gender=d["gender"],
                nationality=d.get("nationality"),
                department=d.get("department"),
                designation=d.get("designation"),
                worksite=d.get("worksite"),
                shift_timing=d.get("shift_timing"),
                contract_start_date=d.get("contract_start_date"),
                contract_end_date=d.get("contract_end_date"),
                visa_expiry_date=d.get("visa_expiry_date"),
                id_expiry_date=d.get("id_expiry_date"),
            )
            db.session.add(e)
            imported.append(d["employee_code"])

        db.session.commit()
        return {"imported": len(imported), "employee_codes": imported, "error": None}
    except Exception as ex:
        db.session.rollback()
        return {"imported": 0, "error": str(ex)}


def generate_template_bytes() -> bytes:
    """Return an Excel template file as bytes."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Employees"
    # Headers
    ws.append(TEMPLATE_HEADERS)
    # Example row
    ws.append([
        "EMP-001", "John Smith", "john.smith@company.com", "+1-555-0101",
        "Engineering", "Software Engineer", "British", "male",
        "Site A", "morning",
        "2025-01-01", "2026-01-01", "2027-06-01", "2027-03-01",
    ])
    # Style headers bold
    from openpyxl.styles import Font
    for cell in ws[1]:
        cell.font = Font(bold=True)

    import io
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
