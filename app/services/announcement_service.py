"""
dwellora — Dedicated Announcements & Acknowledgement Service.

Handles permission-checked announcement creation, scheduling, audience
targeting, attachment metadata, in-app delivery, read tracking, and
mandatory read acknowledgements.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import or_

from app.extensions import db
from app.models.announcement import (
    Announcement,
    AnnouncementReceipt,
    ANNOUNCEMENT_CATEGORIES,
    ANNOUNCEMENT_PRIORITIES,
    ANNOUNCEMENT_AUDIENCES,
)
from app.models.allocation import Allocation
from app.models.building import Building, Floor, Room, Bed
from app.models.employee import Employee
from app.models.user import User
from app.services import notification_service as nsvc
from utils.auth import get_assigned_building_ids


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(val: Any, default: Optional[datetime] = None) -> Optional[datetime]:
    if not val:
        return default
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    s = str(val).strip()
    if len(s) == 10:
        d = date.fromisoformat(s)
        return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _resolve_target_users(
    audience: str,
    target_building_id: Optional[int] = None,
    target_department: Optional[str] = None,
    target_user_ids: Optional[List[int]] = None,
) -> List[User]:
    today = date.today()
    if audience == "all_employees":
        return User.query.filter(User.is_active == True).all()  # noqa: E712

    if audience == "all_residents":
        return (
            User.query
            .outerjoin(Employee, Employee.user_id == User.id)
            .filter(
                User.is_active == True,  # noqa: E712
                or_(User.role == "resident", Employee.id.isnot(None)),
            )
            .distinct()
            .all()
        )

    if audience == "building":
        if not target_building_id:
            raise ValueError("target_building_id is required for 'building' audience.")
        return (
            User.query
            .join(Employee, Employee.user_id == User.id)
            .join(Allocation, Allocation.employee_id == Employee.id)
            .join(Bed, Bed.id == Allocation.bed_id)
            .join(Room, Room.id == Bed.room_id)
            .join(Floor, Floor.id == Room.floor_id)
            .filter(
                User.is_active == True,  # noqa: E712
                Floor.building_id == int(target_building_id),
                Allocation.status.in_(["confirmed", "checked_in"]),
                or_(
                    Allocation.check_out_date.is_(None),
                    Allocation.check_out_date >= today,
                ),
            )
            .distinct()
            .all()
        )

    if audience == "department":
        dept = (target_department or "").strip()
        if not dept:
            raise ValueError("target_department is required for 'department' audience.")
        return (
            User.query
            .join(Employee, Employee.user_id == User.id)
            .filter(
                User.is_active == True,  # noqa: E712
                Employee.department.ilike(dept),
            )
            .distinct()
            .all()
        )

    if audience == "group":
        ids = [int(x) for x in (target_user_ids or []) if str(x).isdigit()]
        if not ids:
            raise ValueError("target_user_ids must contain at least one user ID for 'group' audience.")
        return User.query.filter(
            User.is_active == True,  # noqa: E712
            User.id.in_(ids),
        ).all()

    raise ValueError(f"Invalid audience '{audience}'.")


def _deliver_receipts(ann: Announcement) -> int:
    """Create AnnouncementReceipt & Notification rows for an Announcement if not yet created."""
    if ann.receipts.count() > 0:
        return ann.receipts.count()

    ids = json.loads(ann.target_user_ids) if ann.target_user_ids else None
    users = _resolve_target_users(
        ann.target_audience,
        target_building_id=ann.target_building_id,
        target_department=ann.target_department,
        target_user_ids=ids,
    )
    sender_name = ann.created_by.full_name if ann.created_by else "Team"
    prefix = f"[{ann.priority.upper()}] " if ann.priority in ("important", "urgent") else ""
    body_msg = f"{ann.message}\n\n— {sender_name}"

    import html as _html
    from app.services.allocation_service import _find_active_allocation_obj

    delivered = 0
    now_ts = _now()
    tb = ann.target_building
    tb_parts = []
    if tb:
        tb_label = f"{tb.building_name}" + (f" ({tb.building_code})" if getattr(tb, "building_code", None) else "")
        tb_parts.append(tb_label)
        if getattr(tb, "address", None):
            tb_parts.append(tb.address)
        if getattr(tb, "worksite", None):
            tb_parts.append(f"Worksite: {tb.worksite}")
    target_bldg_str = " · ".join(tb_parts)

    sender_name = ann.created_by.full_name if getattr(ann, "created_by", None) else "dwellora Accommodation Team"
    prio_label = (ann.priority or "normal").upper()
    cat_label = (ann.category or "general").replace("_", " ").title()
    aud_label = (ann.target_audience or "all_residents").replace("_", " ").title()
    email_subject = f"[dwellora] {prefix}{ann.title}"[:200]

    pending_receipts = []
    email_items = []
    for u in users:
        link = "/resident/notifications" if u.role == "resident" else "/manager/notifications"
        notif = nsvc.notify(
            user_id=u.id,
            title=f"{prefix}{ann.title}"[:200],
            message=body_msg,
            notif_type="general",
            link_url=link,
            dedup_hours=0,
            commit=False,
        )
        db.session.flush()
        emp = getattr(u, "employee", None)
        to_email = ((u.email or "").strip() or (
            (emp.email or "").strip() if emp and getattr(emp, "email", None) else ""
        )) or None

        res_loc_str = ""
        if emp:
            alloc = _find_active_allocation_obj(emp.id)
            bed = getattr(alloc, "bed", None) if alloc else None
            room = getattr(bed, "room", None) if bed else None
            floor = getattr(room, "floor", None) if room else None
            rb = getattr(floor, "building", None) if floor else None
            if rb:
                loc_bits = [rb.building_name]
                if getattr(rb, "building_code", None):
                    loc_bits[0] = f"{rb.building_name} ({rb.building_code})"
                if getattr(floor, "floor_name", None):
                    loc_bits.append(floor.floor_name)
                elif getattr(floor, "floor_number", None) is not None:
                    loc_bits.append(f"Floor {floor.floor_number}")
                if getattr(room, "room_number", None):
                    loc_bits.append(f"Room {room.room_number}")
                if getattr(bed, "bed_number", None):
                    loc_bits.append(f"Bed {bed.bed_number}")
                if getattr(rb, "address", None):
                    loc_bits.append(rb.address)
                res_loc_str = " · ".join(loc_bits)

        if to_email:
            recipient_name = getattr(u, "full_name", None) or "Resident"
            text_lines = [
                f"Hello {recipient_name},",
                "",
                f"Announcement: {ann.title}",
                f"Priority: {prio_label} | Category: {cat_label} | Audience: {aud_label}",
            ]
            if target_bldg_str:
                text_lines.append(f"Target Building: {target_bldg_str}")
            if ann.target_department:
                text_lines.append(f"Department: {ann.target_department}")
            if res_loc_str:
                text_lines.append(f"Your Assigned Accommodation: {res_loc_str}")
            text_lines.extend(["", ann.message, ""])
            if ann.require_acknowledgement:
                text_lines.append("Action Required: Please log in to dwellora and acknowledge this announcement.")
            text_lines.append(f"Sent by: {sender_name}")

            prio_color = "#dc2626" if ann.priority == "urgent" else ("#d97706" if ann.priority == "important" else "#2563eb")
            bldg_rows = ""
            if target_bldg_str:
                bldg_rows += f"<tr><td style='padding:4px 8px;color:#64748b;font-size:13px;'><strong>Target Building:</strong></td><td style='padding:4px 8px;color:#0f172a;font-size:13px;'>{_html.escape(target_bldg_str)}</td></tr>"
            if ann.target_department:
                bldg_rows += f"<tr><td style='padding:4px 8px;color:#64748b;font-size:13px;'><strong>Department:</strong></td><td style='padding:4px 8px;color:#0f172a;font-size:13px;'>{_html.escape(ann.target_department)}</td></tr>"
            if res_loc_str:
                bldg_rows += f"<tr><td style='padding:4px 8px;color:#64748b;font-size:13px;'><strong>Your Accommodation:</strong></td><td style='padding:4px 8px;color:#0f172a;font-size:13px;'>{_html.escape(res_loc_str)}</td></tr>"
            ack_banner = (
                "<div style='margin-top:16px;padding:10px 14px;background:#fef3c7;border-left:4px solid #d97706;border-radius:4px;font-size:13px;color:#92400e;'>"
                "<strong>Acknowledgement Required:</strong> Please open your dwellora Notifications portal to acknowledge receipt."
                "</div>"
            ) if ann.require_acknowledgement else ""
            msg_html = "<br>".join(_html.escape(ann.message or "").splitlines())
            html_body = (
                "<div style='font-family:Arial,sans-serif;max-width:600px;margin:0 auto;border:1px solid #e2e8f0;border-radius:8px;overflow:hidden;'>"
                "<div style='background:#0f172a;color:#ffffff;padding:16px 20px;'>"
                "<div style='font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:#94a3b8;'>dwellora Staff Accommodation</div>"
                f"<h2 style='margin:6px 0 0;font-size:18px;color:#ffffff;'>{_html.escape(ann.title)}</h2>"
                "</div>"
                "<div style='padding:20px;background:#ffffff;'>"
                f"<div style='margin-bottom:12px;'><span style='display:inline-block;padding:2px 8px;border-radius:4px;background:{prio_color};color:#fff;font-size:11px;font-weight:700;'>{_html.escape(prio_label)}</span> "
                f"<span style='display:inline-block;padding:2px 8px;border-radius:4px;background:#f1f5f9;color:#334155;font-size:11px;'>{_html.escape(cat_label)}</span></div>"
                f"<p style='font-size:14px;line-height:1.6;color:#1e293b;margin:0 0 16px;'>{msg_html}</p>"
                + (f"<table style='width:100%;border-collapse:collapse;background:#f8fafc;border-radius:6px;margin-bottom:12px;'>{bldg_rows}</table>" if bldg_rows else "")
                + ack_banner
                + f"<p style='margin-top:18px;font-size:12px;color:#64748b;border-top:1px solid #e2e8f0;padding-top:12px;'>Sent by {_html.escape(sender_name)} via dwellora</p>"
                "</div></div>"
            )
            email_items.append({
                "to": to_email,
                "subject": email_subject,
                "text": "\n".join(text_lines),
                "html": html_body,
            })

        pending_receipts.append((u, notif, to_email))

    email_results = nsvc.send_email_batch(email_items) if email_items else {}

    for u, notif, to_email in pending_receipts:
        email_ok = bool(to_email and email_results.get(to_email.lower(), False))
        db.session.add(AnnouncementReceipt(
            announcement_id=ann.id,
            user_id=u.id,
            notification_id=notif.id if notif else None,
            email_sent=email_ok,
            email_address=to_email,
            email_sent_at=now_ts if email_ok else None,
        ))
        delivered += 1
    db.session.commit()
    return delivered


def publish_due_announcements() -> int:
    """Publish any scheduled announcements whose publish_at has arrived."""
    now = _now()
    due = Announcement.query.filter(
        Announcement.is_published == False,  # noqa: E712
        Announcement.publish_at <= now,
    ).all()
    count = 0
    for ann in due:
        ann.is_published = True
        _deliver_receipts(ann)
        count += 1
    if count:
        db.session.commit()
    return count


def _serialize_announcement(ann: Announcement, receipt: Optional[AnnouncementReceipt] = None) -> Dict[str, Any]:
    total = ann.receipts.count()
    read_c = ann.receipts.filter_by(is_read=True).count()
    ack_c = ann.receipts.filter_by(is_acknowledged=True).count()
    email_c = ann.receipts.filter_by(email_sent=True).count()
    data: Dict[str, Any] = {
        "id": ann.id,
        "title": ann.title,
        "message": ann.message,
        "category": ann.category,
        "priority": ann.priority,
        "target_audience": ann.target_audience,
        "target_building_id": ann.target_building_id,
        "target_building_name": ann.target_building.building_name if ann.target_building else None,
        "target_department": ann.target_department,
        "attachment_path": ann.attachment_path,
        "attachment_name": ann.attachment_name,
        "publish_at": ann.publish_at.isoformat() if ann.publish_at else None,
        "expires_at": ann.expires_at.isoformat() if ann.expires_at else None,
        "require_acknowledgement": ann.require_acknowledgement,
        "is_published": ann.is_published,
        "created_by_id": ann.created_by_id,
        "created_by_name": ann.created_by.full_name if ann.created_by else "Admin Team",
        "created_at": ann.created_at.isoformat() if ann.created_at else None,
        "stats": {
            "total_recipients": total,
            "read_count": read_c,
            "acknowledged_count": ack_c,
            "pending_ack_count": max(total - ack_c, 0) if ann.require_acknowledgement else 0,
            "email_sent_count": email_c,
        },
    }
    if receipt is not None:
        data["is_read"] = receipt.is_read
        data["read_at"] = receipt.read_at.isoformat() if receipt.read_at else None
        data["is_acknowledged"] = receipt.is_acknowledged
        data["acknowledged_at"] = receipt.acknowledged_at.isoformat() if receipt.acknowledged_at else None
    return data


def _check_sender_permissions(actor: User, audience: str, building_id: Optional[int]) -> None:
    if not actor or not actor.is_active:
        raise PermissionError("Account is inactive.")
    if actor.role == "admin":
        return
    if getattr(actor, "can_announce", False):
        return
    if actor.role != "manager":
        raise PermissionError("You do not have permission to create announcements.")

    assigned = get_assigned_building_ids(actor)
    if assigned is not None:
        if audience == "all_employees":
            raise PermissionError("Scoped Accommodation Managers cannot send company-wide announcements.")
        if audience == "building":
            if not building_id or int(building_id) not in assigned:
                raise PermissionError("You can only send announcements to your assigned buildings.")


def create_announcement(actor: User, data: Dict[str, Any]) -> Dict[str, Any]:
    title = (data.get("title") or "").strip()
    message = (data.get("message") or "").strip()
    category = (data.get("category") or "general").strip().lower()
    priority = (data.get("priority") or "normal").strip().lower()
    audience = (data.get("target_audience") or data.get("audience") or "all_residents").strip().lower()
    bldg_id = data.get("target_building_id") or data.get("building_id") or None
    bldg_id = int(bldg_id) if bldg_id else None
    dept = (data.get("target_department") or data.get("department") or "").strip() or None
    user_ids = data.get("target_user_ids")
    if isinstance(user_ids, str):
        user_ids = [int(x.strip()) for x in user_ids.split(",") if x.strip().isdigit()]

    _check_sender_permissions(actor, audience, bldg_id)

    if len(title) < 3 or len(title) > 200:
        raise ValueError("Announcement title must be between 3 and 200 characters.")
    if len(message) < 5:
        raise ValueError("Announcement message must be at least 5 characters.")
    if category not in ANNOUNCEMENT_CATEGORIES:
        raise ValueError(f"category must be one of {ANNOUNCEMENT_CATEGORIES}.")
    if priority not in ANNOUNCEMENT_PRIORITIES:
        raise ValueError(f"priority must be one of {ANNOUNCEMENT_PRIORITIES}.")
    if audience not in ANNOUNCEMENT_AUDIENCES:
        raise ValueError(f"target_audience must be one of {ANNOUNCEMENT_AUDIENCES}.")

    now = _now()
    publish_at = _parse_dt(data.get("publish_at"), default=now)
    expires_at = _parse_dt(data.get("expires_at"), default=None)
    if expires_at and publish_at and expires_at <= publish_at:
        raise ValueError("Expiry date must be after publish date.")

    # Validate target audience upfront so invalid/empty group fails cleanly
    _resolve_target_users(audience, bldg_id, dept, user_ids)

    immediate = bool(data.get("send_now", True)) or (publish_at <= now)
    ann = Announcement(
        created_by_id=actor.id,
        title=title,
        message=message,
        category=category,
        priority=priority,
        target_audience=audience,
        target_building_id=bldg_id,
        target_department=dept,
        target_user_ids=json.dumps(user_ids) if user_ids else None,
        attachment_path=data.get("attachment_path") or None,
        attachment_name=data.get("attachment_name") or None,
        publish_at=now if immediate else publish_at,
        expires_at=expires_at,
        require_acknowledgement=bool(data.get("require_acknowledgement", False)),
        is_published=immediate,
    )
    db.session.add(ann)
    db.session.commit()

    if immediate:
        _deliver_receipts(ann)

    return _serialize_announcement(ann)


def update_announcement(actor: User, ann_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    if not actor or actor.role != "admin":
        raise PermissionError("Only Admins can edit announcements.")
    ann = db.session.get(Announcement, ann_id)
    if ann is None:
        raise ValueError(f"Announcement {ann_id} not found.")

    if "title" in data and data["title"]:
        ann.title = data["title"].strip()[:200]
    if "message" in data and data["message"]:
        ann.message = data["message"].strip()
    if "category" in data and data["category"] in ANNOUNCEMENT_CATEGORIES:
        ann.category = data["category"]
    if "priority" in data and data["priority"] in ANNOUNCEMENT_PRIORITIES:
        ann.priority = data["priority"]
    if "require_acknowledgement" in data:
        ann.require_acknowledgement = bool(data["require_acknowledgement"])
    if "expires_at" in data:
        ann.expires_at = _parse_dt(data["expires_at"])

    db.session.commit()
    return _serialize_announcement(ann)


def delete_announcement(actor: User, ann_id: int) -> None:
    if not actor or actor.role != "admin":
        raise PermissionError("Only Admins can delete announcements.")
    ann = db.session.get(Announcement, ann_id)
    if ann is None:
        raise ValueError(f"Announcement {ann_id} not found.")
    db.session.delete(ann)
    db.session.commit()


def list_announcements_for_sender(actor: User, category: Optional[str] = None) -> List[Dict[str, Any]]:
    publish_due_announcements()
    q = Announcement.query.order_by(Announcement.created_at.desc())
    if actor.role == "manager":
        assigned = get_assigned_building_ids(actor)
        if assigned is not None:
            q = q.filter(
                or_(
                    Announcement.created_by_id == actor.id,
                    Announcement.target_building_id.in_(assigned),
                )
            )
    elif actor.role != "admin" and getattr(actor, "can_announce", False):
        q = q.filter(Announcement.created_by_id == actor.id)

    if category and category in ANNOUNCEMENT_CATEGORIES:
        q = q.filter(Announcement.category == category)
    return [_serialize_announcement(a) for a in q.limit(50).all()]


def list_announcements_for_user(user_id: int, category: Optional[str] = None) -> List[Dict[str, Any]]:
    publish_due_announcements()
    now = _now()
    q = (
        db.session.query(Announcement, AnnouncementReceipt)
        .join(AnnouncementReceipt, AnnouncementReceipt.announcement_id == Announcement.id)
        .filter(
            AnnouncementReceipt.user_id == user_id,
            Announcement.is_published == True,  # noqa: E712
            or_(Announcement.expires_at.is_(None), Announcement.expires_at >= now),
        )
        .order_by(Announcement.publish_at.desc())
    )
    if category and category in ANNOUNCEMENT_CATEGORIES:
        q = q.filter(Announcement.category == category)
    return [_serialize_announcement(a, r) for a, r in q.limit(50).all()]


def mark_announcement_read(user_id: int, ann_id: int) -> Dict[str, Any]:
    receipt = AnnouncementReceipt.query.filter_by(announcement_id=ann_id, user_id=user_id).first()
    if receipt is None:
        raise ValueError("Announcement not found for your account.")
    if not receipt.is_read:
        receipt.is_read = True
        receipt.read_at = _now()
        if receipt.notification_id:
            nsvc.mark_read(user_id, receipt.notification_id)
        db.session.commit()
    return _serialize_announcement(receipt.announcement, receipt)


def acknowledge_announcement(user_id: int, ann_id: int) -> Dict[str, Any]:
    receipt = AnnouncementReceipt.query.filter_by(announcement_id=ann_id, user_id=user_id).first()
    if receipt is None:
        raise ValueError("Announcement not found for your account.")
    now = _now()
    if not receipt.is_read:
        receipt.is_read = True
        receipt.read_at = now
        if receipt.notification_id:
            nsvc.mark_read(user_id, receipt.notification_id)
    receipt.is_acknowledged = True
    receipt.acknowledged_at = now
    db.session.commit()
    return _serialize_announcement(receipt.announcement, receipt)


def get_announcement_stats(actor: User, ann_id: int) -> Dict[str, Any]:
    ann = db.session.get(Announcement, ann_id)
    if ann is None:
        raise ValueError(f"Announcement {ann_id} not found.")
    if actor.role != "admin" and ann.created_by_id != actor.id:
        raise PermissionError("You do not have permission to view stats for this announcement.")
    base = _serialize_announcement(ann)
    base["recipients"] = [
        {
            "user_id": r.user_id,
            "full_name": r.user.full_name if r.user else "—",
            "email": r.user.email if r.user else "—",
            "is_read": r.is_read,
            "is_acknowledged": r.is_acknowledged,
            "acknowledged_at": r.acknowledged_at.isoformat() if r.acknowledged_at else None,
            "email_sent": r.email_sent,
            "email_address": r.email_address,
        }
        for r in ann.receipts.all()
    ]
    return base
