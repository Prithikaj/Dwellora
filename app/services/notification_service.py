"""
dwellora — Notification service (Phase 21).

Provides:
  - notify()       create a single in-app notification
  - notify_many()  create notifications for multiple users
  - Event helpers  one function per application event trigger
  - list_for_user() paginated notifications for a user
  - mark_read()    mark one or all notifications read
  - unread_count() fast badge counter

Duplicate prevention: each call to an event helper checks whether an
identical (user_id, notif_type, title) notification was already created
in the last 24 hours before inserting a new one.

SMS: provider interface with mock mode.  Set SMS_PROVIDER=mock in .env
to log SMS instead of sending (default).  Real providers can be dropped in
by implementing _sms_send().
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import or_

from app.extensions import db
from app.models.notification import Notification, NOTIFICATION_TYPES
from app.models.user import User


# --------------------------------------------------------------------------- #
# Core helpers                                                                #
# --------------------------------------------------------------------------- #

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dedup_key(user_id: int, title: str, notif_type: str) -> str:
    raw = f"{user_id}:{title}:{notif_type}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _already_notified(user_id: int, title: str, notif_type: str,
                       window_hours: int = 24) -> bool:
    """Return True if an identical notification was sent within window_hours."""
    since = _now() - timedelta(hours=window_hours)
    return bool(
        Notification.query.filter(
            Notification.user_id == user_id,
            Notification.title == title,
            Notification.notif_type == notif_type,
            Notification.created_at >= since,
        ).first()
    )


# --------------------------------------------------------------------------- #
# Public API                                                                  #
# --------------------------------------------------------------------------- #

def notify(
    user_id: int,
    title: str,
    message: str,
    notif_type: str = "general",
    link_url: Optional[str] = None,
    dedup_hours: int = 24,
    commit: bool = True,
) -> Optional[Notification]:
    """
    Create an in-app notification for one user.

    Returns the Notification or None if deduplication blocked it.
    """
    if notif_type not in NOTIFICATION_TYPES:
        notif_type = "general"

    if dedup_hours > 0 and _already_notified(user_id, title, notif_type, dedup_hours):
        return None

    n = Notification(
        user_id=user_id, title=title[:200], message=message,
        notif_type=notif_type, link_url=link_url,
    )
    db.session.add(n)
    if commit:
        db.session.commit()
    return n


def notify_many(
    user_ids: List[int],
    title: str,
    message: str,
    notif_type: str = "general",
    link_url: Optional[str] = None,
    dedup_hours: int = 24,
) -> int:
    """Create notifications for multiple users. Returns count created."""
    created = 0
    for uid in user_ids:
        n = notify(uid, title, message, notif_type, link_url,
                   dedup_hours=dedup_hours, commit=False)
        if n:
            created += 1
    if created:
        db.session.commit()
    return created


def list_for_user(
    user_id: int,
    unread_only: bool = False,
    notif_type: Optional[str] = None,
    page: int = 1,
    per_page: int = 20,
) -> Tuple[List[Dict], Dict]:
    """Return paginated notifications for a user."""
    q = Notification.query.filter_by(user_id=user_id)
    if unread_only:
        q = q.filter_by(is_read=False)
    if notif_type:
        q = q.filter_by(notif_type=notif_type)
    q = q.order_by(Notification.created_at.desc())

    total = q.count()
    items = q.offset((page - 1) * per_page).limit(per_page).all()
    pages = max(1, (total + per_page - 1) // per_page)

    result = [
        {
            "id":          n.id,
            "title":       n.title,
            "message":     n.message,
            "notif_type":  n.notif_type,
            "is_read":     n.is_read,
            "link_url":    n.link_url,
            "created_at":  n.created_at.isoformat() if n.created_at else None,
            "read_at":     n.read_at.isoformat()    if n.read_at    else None,
        }
        for n in items
    ]
    meta = {"page": page, "per_page": per_page, "total": total,
            "pages": pages, "has_next": page < pages, "has_prev": page > 1}
    return result, meta


def unread_count(user_id: int) -> int:
    return Notification.query.filter_by(user_id=user_id, is_read=False).count()


def mark_read(user_id: int, notification_id: Optional[int] = None) -> int:
    """
    Mark notification(s) as read.
    If notification_id is None, mark ALL unread for user.
    Returns count updated.
    """
    now = _now()
    q = Notification.query.filter_by(user_id=user_id, is_read=False)
    if notification_id:
        q = q.filter_by(id=notification_id)
    count = q.count()
    q.update({"is_read": True, "read_at": now})
    db.session.commit()
    return count


def mark_unread(user_id: int, notification_id: int) -> bool:
    n = Notification.query.filter_by(id=notification_id, user_id=user_id).first()
    if not n:
        return False
    n.is_read = False
    n.read_at = None
    db.session.commit()
    return True


def delete_notification(user_id: int, notification_id: int) -> bool:
    n = Notification.query.filter_by(id=notification_id, user_id=user_id).first()
    if not n:
        return False
    db.session.delete(n)
    db.session.commit()
    return True


# --------------------------------------------------------------------------- #
# Event-based helpers                                                         #
# --------------------------------------------------------------------------- #

def _get_user_id(employee_id: Optional[int]) -> Optional[int]:
    if not employee_id:
        return None
    from app.models.employee import Employee
    e = db.session.get(Employee, employee_id)
    return e.user_id if e else None


def _manager_user_ids() -> List[int]:
    return [u.id for u in User.query.filter(
        User.role.in_(["admin", "manager"]), User.is_active == True  # noqa
    ).all()]


# --- Accommodation events ---

def on_allocation_request_submitted(employee_id: int, request_id: int) -> None:
    """Notify resident + all managers when a request is submitted."""
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               "Accommodation Request Submitted",
               f"Your accommodation request #{request_id} has been submitted and is pending review.",
               notif_type="allocation",
               link_url="/resident/my-requests")
    notify_many(
        _manager_user_ids(),
        "New Accommodation Request",
        f"Request #{request_id} from employee {employee_id} is awaiting review.",
        notif_type="allocation",
        link_url="/allocation-requests",
    )


def on_allocation_request_approved(employee_id: int, request_id: int,
                                    allocation_id: int) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               "Accommodation Request Approved",
               f"Your request #{request_id} has been approved. Allocation #{allocation_id} created.",
               notif_type="allocation",
               link_url="/resident/my-allocation")


def on_allocation_request_rejected(employee_id: int, request_id: int,
                                    reason: str) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               "Accommodation Request Rejected",
               f"Your request #{request_id} was rejected. Reason: {reason}",
               notif_type="allocation",
               link_url="/resident/my-requests")


def on_allocation_created(employee_id: int, allocation_id: int,
                           building_name: str, room_number: str) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               "Accommodation Allocated",
               f"You have been allocated to Room {room_number} in {building_name}. "
               f"Allocation #{allocation_id}.",
               notif_type="allocation",
               link_url="/resident/my-allocation")


def on_checkin_completed(employee_id: int, allocation_id: int) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               "Check-in Confirmed",
               f"Your check-in for allocation #{allocation_id} has been confirmed. Welcome!",
               notif_type="allocation",
               link_url="/resident/my-allocation")


def on_checkout_reminder(employee_id: int, allocation_id: int,
                          checkout_date: str) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               "Upcoming Check-out Reminder",
               f"Your allocation #{allocation_id} is scheduled for checkout on {checkout_date}.",
               notif_type="allocation",
               link_url="/resident/my-allocation",
               dedup_hours=12)


def on_room_transfer(employee_id: int, old_room: str, new_room: str) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               "Room Transfer Completed",
               f"You have been transferred from Room {old_room} to Room {new_room}.",
               notif_type="allocation",
               link_url="/resident/my-allocation")


# --- Maintenance events ---

def on_maintenance_raised(employee_id: int, request_id: int,
                           category: str) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               "Maintenance Request Submitted",
               f"Your {category} maintenance request #{request_id} has been submitted.",
               notif_type="maintenance",
               link_url="/resident/maintenance")
    notify_many(
        _manager_user_ids(),
        f"New Maintenance Request #{request_id}",
        f"A {category} request has been raised by employee {employee_id}.",
        notif_type="maintenance",
        link_url="/maintenance",
    )


def on_technician_assigned(employee_id: int, request_id: int,
                            technician_name: str) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               "Technician Assigned",
               f"Technician {technician_name} has been assigned to your request #{request_id}.",
               notif_type="maintenance",
               link_url="/resident/maintenance")


def on_maintenance_resolved(employee_id: int, request_id: int) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               "Maintenance Resolved",
               f"Your maintenance request #{request_id} has been resolved. "
               "Please confirm if the issue is fixed.",
               notif_type="maintenance",
               link_url="/resident/maintenance")


# --- Billing events ---

def on_statement_generated(employee_id: int, statement_id: int,
                             period: str, net_payable: str) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               "Monthly Statement Issued",
               f"Your statement for {period} is ready. Net payable: {net_payable}.",
               notif_type="billing",
               link_url=f"/resident/statements/{statement_id}")


# --- Document expiry events ---

def on_visa_expiry_approaching(employee_id: int, days_left: int,
                                expiry_date: str) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        urgency = "⚠️ " if days_left <= 7 else ""
        notify(uid,
               f"{urgency}Visa Expiring in {days_left} Day(s)",
               f"Your visa expires on {expiry_date}. Please renew before it expires.",
               notif_type="document",
               link_url="/resident/documents",
               dedup_hours=12)


def on_id_expiry_approaching(employee_id: int, days_left: int,
                               expiry_date: str) -> None:
    uid = _get_user_id(employee_id)
    if uid:
        notify(uid,
               f"ID Document Expiring in {days_left} Day(s)",
               f"Your ID document expires on {expiry_date}. Please renew promptly.",
               notif_type="document",
               link_url="/resident/documents",
               dedup_hours=12)


# --- System / admin events ---

def on_system_event(title: str, message: str,
                     target_roles: Optional[List[str]] = None) -> None:
    """Broadcast a system notification to all admins (and optionally managers)."""
    roles = target_roles or ["admin"]
    user_ids = [u.id for u in User.query.filter(
        User.role.in_(roles), User.is_active == True  # noqa
    ).all()]
    notify_many(user_ids, title, message, notif_type="system")


def broadcast_announcement(
    title: str,
    message: str,
    audience: str = "all_residents",
    building_id: Optional[int] = None,
    department: Optional[str] = None,
    notif_type: str = "general",
    sender_name: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Broadcast a general announcement notification from Admin/Manager to all
    targeted employees / residents (or all active users).
    """
    from datetime import date
    from app.models.employee import Employee
    from app.models.allocation import Allocation
    from app.models.building import Bed, Room, Floor

    clean_title = (title or "").strip()
    clean_msg   = (message or "").strip()
    if len(clean_title) < 3:
        raise ValueError("title must be at least 3 characters.")
    if len(clean_title) > 200:
        raise ValueError("title must be at most 200 characters.")
    if len(clean_msg) < 5:
        raise ValueError("message must be at least 5 characters.")

    valid_audiences = ("all_residents", "all_users", "building", "department")
    if audience not in valid_audiences:
        raise ValueError(f"audience must be one of {valid_audiences}.")

    if notif_type not in ("general", "system", "maintenance"):
        notif_type = "general"

    if audience == "all_users":
        users = User.query.filter(User.is_active == True).all()  # noqa: E712
    elif audience == "building":
        if not building_id:
            raise ValueError("building_id is required when audience is 'building'.")
        today = date.today()
        users = (
            User.query
            .join(Employee, Employee.user_id == User.id)
            .join(Allocation, Allocation.employee_id == Employee.id)
            .join(Bed, Bed.id == Allocation.bed_id)
            .join(Room, Room.id == Bed.room_id)
            .join(Floor, Floor.id == Room.floor_id)
            .filter(
                User.is_active == True,  # noqa: E712
                Floor.building_id == int(building_id),
                Allocation.status.in_(["confirmed", "checked_in"]),
                or_(
                    Allocation.check_out_date.is_(None),
                    Allocation.check_out_date >= today,
                ),
            )
            .distinct()
            .all()
        )
    elif audience == "department":
        dept = (department or "").strip()
        if not dept:
            raise ValueError("department is required when audience is 'department'.")
        users = (
            User.query
            .join(Employee, Employee.user_id == User.id)
            .filter(
                User.is_active == True,  # noqa: E712
                Employee.department.ilike(dept),
            )
            .distinct()
            .all()
        )
    else:
        # all_residents: every active resident account or user with an Employee record
        users = (
            User.query
            .outerjoin(Employee, Employee.user_id == User.id)
            .filter(
                User.is_active == True,  # noqa: E712
                or_(User.role == "resident", Employee.id.isnot(None)),
            )
            .distinct()
            .all()
        )

    body_text = f"{clean_msg}\n\n— {sender_name}" if sender_name else clean_msg
    sent = 0
    for u in users:
        link = "/resident/notifications" if u.role == "resident" else "/manager/notifications"
        n = notify(
            user_id=u.id,
            title=clean_title,
            message=body_text,
            notif_type=notif_type,
            link_url=link,
            dedup_hours=0,
            commit=False,
        )
        if n:
            sent += 1
    if sent:
        db.session.commit()

    return {
        "sent": sent,
        "audience": audience,
        "title": clean_title,
        "notif_type": notif_type,
    }


# --------------------------------------------------------------------------- #
# SMS mock & Gmail SMTP Email Notifications                                   #
# --------------------------------------------------------------------------- #

def _env_cfg(name: str, default: str = "") -> str:
    val = (os.environ.get(name) or "").strip().strip('"').strip("'")
    if not val:
        try:
            from dotenv import dotenv_values
            from app.config import BASE_DIR
            val = (dotenv_values(BASE_DIR / ".env").get(name) or "").strip().strip('"').strip("'")
        except Exception:
            pass
    return val or default


def _is_testing_mode() -> bool:
    try:
        from flask import has_app_context, current_app
        return bool(has_app_context() and current_app.config.get("TESTING"))
    except Exception:
        return False


def send_sms(phone: str, message: str) -> bool:
    """Mock SMS helper kept for notification test compatibility."""
    import logging
    clean_phone = (phone or "").strip()
    if not clean_phone:
        return False
    logging.getLogger("dwellora.sms").info(
        "[SMS MOCK] To: %s | %s", clean_phone, (message or "")[:160]
    )
    return True


def send_email_batch(messages: List[Dict[str, Optional[str]]]) -> Dict[str, bool]:
    """
    Send multiple emails over a single Gmail SMTP (STARTTLS) connection.

    Each item in *messages* is: {"to": str, "subject": str, "text": str, "html": Optional[str]}.
    Returns {lowercase_email: bool}.
    """
    import logging
    import re
    import smtplib
    from email.message import EmailMessage
    from email.utils import formataddr

    logger = logging.getLogger("dwellora.email")
    results: Dict[str, bool] = {}
    valid_msgs: List[Dict[str, Optional[str]]] = []

    for item in messages:
        to_addr = (item.get("to") or "").strip()
        if not to_addr or "@" not in to_addr:
            continue
        results[to_addr.lower()] = False
        valid_msgs.append({**item, "to": to_addr})

    if not valid_msgs:
        return results

    provider = "mock" if _is_testing_mode() else _env_cfg("EMAIL_PROVIDER", "mock").lower()
    if provider == "mock":
        for item in valid_msgs:
            logger.info("[EMAIL MOCK] To: %s | Subject: %s", item["to"], item.get("subject", ""))
            results[item["to"].lower()] = True
        return results

    if provider not in ("gmail", "smtp"):
        logger.warning("Unsupported EMAIL_PROVIDER=%r; emails skipped.", provider)
        return results

    host = _env_cfg("SMTP_HOST", "smtp.gmail.com")
    try:
        port = int(_env_cfg("SMTP_PORT", "587"))
    except ValueError:
        port = 587
    smtp_user = _env_cfg("SMTP_USER")
    smtp_pwd = re.sub(r"\s+", "", _env_cfg("SMTP_APP_PASSWORD"))
    from_name = _env_cfg("SMTP_FROM_NAME", "dwellora Accommodation Team")

    if not (smtp_user and smtp_pwd):
        logger.warning(
            "Gmail SMTP credentials missing (SMTP_USER / SMTP_APP_PASSWORD); skipped %d email(s).",
            len(valid_msgs),
        )
        return results

    try:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_pwd)
            for item in valid_msgs:
                try:
                    msg = EmailMessage()
                    msg["From"] = formataddr((from_name, smtp_user))
                    msg["To"] = item["to"]
                    msg["Subject"] = item.get("subject") or "dwellora Notification"
                    msg.set_content(item.get("text") or "")
                    if item.get("html"):
                        msg.add_alternative(item["html"], subtype="html")
                    server.send_message(msg)
                    results[item["to"].lower()] = True
                except Exception as exc:
                    logger.error("Failed sending email to %s: %s", item["to"], exc)
    except Exception as exc:
        logger.error("Gmail SMTP connection/login failed (%s:%s): %s", host, port, exc)

    return results


def send_email(
    to_email: str,
    subject: str,
    text_body: str,
    html_body: Optional[str] = None,
) -> bool:
    """Send a single email notification via Gmail SMTP (or mock in testing)."""
    res = send_email_batch([{"to": to_email, "subject": subject, "text": text_body, "html": html_body}])
    return bool(res.get((to_email or "").strip().lower(), False))
