"""
dwellora — Notification routes (Phase 21).

GET  /api/notifications              list (own for residents; all-user query for managers)
GET  /api/notifications/count        unread count badge
POST /api/notifications/<id>/read    mark one read
POST /api/notifications/read-all     mark all read
DELETE /api/notifications/<id>       delete one

HTML:
GET /resident/notifications          notification centre (resident)
GET /manager/notifications           notification centre (manager)
"""

import os
import uuid
from flask import Blueprint, jsonify, request, render_template, abort, redirect, url_for, current_app
from flask_login import current_user
from werkzeug.utils import secure_filename

from app.services import notification_service as nsvc
from app.services import announcement_service as asvc
from utils.auth import (
    resident_required,
    manager_required,
    admin_required,
    announce_required,
    get_assigned_building_ids,
    log_audit,
)

notification_bp = Blueprint("notification", __name__)


def _ok(data, status=200):
    return jsonify(data), status


def _err(msg, status=400):
    return jsonify({"error": msg}), status


def _pages():
    page     = max(1, request.args.get("page",     1,  type=int))
    per_page = max(1, min(100, request.args.get("per_page", 20, type=int)))
    return page, per_page


# --------------------------------------------------------------------------- #
# API                                                                         #
# --------------------------------------------------------------------------- #

@notification_bp.get("/api/notifications")
@resident_required
def api_list():
    page, per_page = _pages()
    unread_only = request.args.get("unread_only", "false").lower() == "true"
    notif_type  = request.args.get("type")

    items, meta = nsvc.list_for_user(
        user_id=current_user.id,
        unread_only=unread_only,
        notif_type=notif_type,
        page=page, per_page=per_page,
    )
    return _ok({"notifications": items, "meta": meta})


@notification_bp.get("/api/notifications/count")
@resident_required
def api_count():
    return _ok({"unread": nsvc.unread_count(current_user.id)})


@notification_bp.post("/api/notifications/<int:notif_id>/read")
@resident_required
def api_mark_read(notif_id: int):
    n = nsvc.mark_read(current_user.id, notif_id)
    return _ok({"updated": n})


@notification_bp.post("/api/notifications/read-all")
@resident_required
def api_read_all():
    n = nsvc.mark_read(current_user.id)
    return _ok({"updated": n})


@notification_bp.delete("/api/notifications/<int:notif_id>")
@resident_required
def api_delete(notif_id: int):
    ok = nsvc.delete_notification(current_user.id, notif_id)
    return _ok({"deleted": ok}) if ok else _err("Notification not found.", 404)


@notification_bp.post("/api/notifications/announce")
@announce_required
def api_announce():
    """Backward-compatible quick announcement endpoint -> delegates to announcement_service."""
    body = request.get_json(silent=True) or {}
    audience = body.get("audience", "all_residents")
    if audience == "all_users":
        audience = "all_employees"
    try:
        ann = asvc.create_announcement(current_user, {
            "title": body.get("title", ""),
            "message": body.get("message", ""),
            "category": body.get("notif_type", "general"),
            "priority": body.get("priority", "normal"),
            "target_audience": audience,
            "target_building_id": body.get("building_id"),
            "target_department": body.get("department"),
            "require_acknowledgement": body.get("require_acknowledgement", False),
            "send_now": True,
        })
        log_audit("announce", "Announcement", ann["id"],
                  f"Announcement '{ann['title']}' sent to {ann['stats']['total_recipients']} recipient(s).")
        return _ok({
            **ann,
            "sent": ann["stats"]["total_recipients"],
            "audience": audience,
        }, 201)
    except PermissionError as e:
        return _err(str(e), 403)
    except (ValueError, TypeError) as e:
        return _err(str(e), 400)


# --------------------------------------------------------------------------- #
# Announcements API (create, upload attachment, read, ack, stats, edit/delete)#
# --------------------------------------------------------------------------- #

_ANN_ALLOWED_EXT = {"pdf", "png", "jpg", "jpeg", "webp", "txt", "doc", "docx"}


@notification_bp.post("/api/announcements/upload")
@announce_required
def api_upload_announcement_attachment():
    """Upload PDF, image, or document attachment for an announcement (max 5 MB)."""
    f = request.files.get("file")
    if not f or not f.filename:
        return _err("No file provided.", 400)
    safe = secure_filename(f.filename)
    ext = safe.rsplit(".", 1)[-1].lower() if "." in safe else ""
    if ext not in _ANN_ALLOWED_EXT:
        return _err(f"Unsupported file type. Allowed: {', '.join(sorted(_ANN_ALLOWED_EXT))}.", 400)
    f.seek(0, os.SEEK_END)
    size = f.tell()
    f.seek(0)
    if size > 5 * 1024 * 1024:
        return _err("Attachment exceeds 5 MB limit.", 400)

    folder = os.path.join(str(current_app.config["UPLOAD_FOLDER"]), "announcements")
    os.makedirs(folder, exist_ok=True)
    fname = f"{uuid.uuid4().hex[:12]}_{safe}"
    f.save(os.path.join(folder, fname))
    return _ok({"path": f"uploads/announcements/{fname}", "name": safe}, 201)


@notification_bp.get("/api/announcements")
@resident_required
def api_list_announcements():
    category = request.args.get("category")
    scope = request.args.get("scope")
    if scope == "sent" and (current_user.role in ("admin", "manager") or getattr(current_user, "can_announce", False)):
        return _ok({"announcements": asvc.list_announcements_for_sender(current_user, category=category)})
    return _ok({"announcements": asvc.list_announcements_for_user(current_user.id, category=category)})


@notification_bp.post("/api/announcements")
@announce_required
def api_create_announcement():
    body = request.get_json(silent=True) or {}
    try:
        ann = asvc.create_announcement(current_user, body)
        log_audit("create", "Announcement", ann["id"],
                  f"Created announcement '{ann['title']}' ({ann['target_audience']})")
        return _ok(ann, 201)
    except PermissionError as e:
        return _err(str(e), 403)
    except (ValueError, TypeError) as e:
        return _err(str(e), 400)


@notification_bp.patch("/api/announcements/<int:ann_id>")
@admin_required
def api_update_announcement(ann_id: int):
    body = request.get_json(silent=True) or {}
    try:
        ann = asvc.update_announcement(current_user, ann_id, body)
        log_audit("update", "Announcement", ann_id, f"Admin edited announcement {ann_id}")
        return _ok(ann)
    except PermissionError as e:
        return _err(str(e), 403)
    except ValueError as e:
        return _err(str(e), 404 if "not found" in str(e).lower() else 400)


@notification_bp.delete("/api/announcements/<int:ann_id>")
@admin_required
def api_delete_announcement(ann_id: int):
    try:
        asvc.delete_announcement(current_user, ann_id)
        log_audit("delete", "Announcement", ann_id, f"Admin deleted announcement {ann_id}")
        return _ok({"deleted": True})
    except PermissionError as e:
        return _err(str(e), 403)
    except ValueError as e:
        return _err(str(e), 404)


@notification_bp.post("/api/announcements/<int:ann_id>/read")
@resident_required
def api_read_announcement(ann_id: int):
    try:
        return _ok(asvc.mark_announcement_read(current_user.id, ann_id))
    except ValueError as e:
        return _err(str(e), 404)


@notification_bp.post("/api/announcements/<int:ann_id>/acknowledge")
@resident_required
def api_ack_announcement(ann_id: int):
    try:
        return _ok(asvc.acknowledge_announcement(current_user.id, ann_id))
    except ValueError as e:
        return _err(str(e), 404)


@notification_bp.get("/api/announcements/<int:ann_id>/stats")
@announce_required
def api_announcement_stats(ann_id: int):
    try:
        return _ok(asvc.get_announcement_stats(current_user, ann_id))
    except PermissionError as e:
        return _err(str(e), 403)
    except ValueError as e:
        return _err(str(e), 404)


# --------------------------------------------------------------------------- #
# HTML pages                                                                  #
# --------------------------------------------------------------------------- #

@notification_bp.get("/notifications")
@resident_required
def notifications_home():
    if current_user.role == "resident":
        return redirect(url_for("notification.resident_notifications"))
    return redirect(url_for("notification.manager_notifications"))


@notification_bp.get("/resident/notifications")
@resident_required
def resident_notifications():
    from app.models.building import Building
    from app.models.user import User
    from app.services.employee_service import distinct_departments

    page, _ = _pages()
    cat = request.args.get("category") or None
    items, meta = nsvc.list_for_user(current_user.id, page=page, per_page=20)
    announcements = asvc.list_announcements_for_user(current_user.id, category=cat)
    can_announce = bool(getattr(current_user, "can_announce", False))
    buildings = Building.query.filter_by(is_active=True).order_by(Building.building_name).all() if can_announce else []
    departments = distinct_departments() if can_announce else []
    recipients = User.query.filter_by(is_active=True).order_by(User.full_name).all() if can_announce else []
    return render_template(
        "resident/notifications.html",
        notifications=items,
        meta=meta,
        announcements=announcements,
        selected_category=cat or "",
        can_announce=can_announce,
        buildings=buildings,
        departments=departments,
        recipients=recipients,
    )


def _render_notifications_center(template_name: str):
    from app.models.building import Building
    from app.models.user import User
    from app.services.employee_service import distinct_departments

    page, _ = _pages()
    cat = request.args.get("category") or None
    items, meta = nsvc.list_for_user(current_user.id, page=page, per_page=30)
    bq = Building.query.filter_by(is_active=True).order_by(Building.building_name)
    allowed_bids = get_assigned_building_ids(current_user)
    if allowed_bids is not None:
        bq = bq.filter(Building.id.in_(allowed_bids))
    buildings = bq.all()
    departments = distinct_departments()
    recipients = User.query.filter_by(is_active=True).order_by(User.full_name).all()
    sent_announcements = asvc.list_announcements_for_sender(current_user, category=cat)
    return render_template(
        template_name,
        notifications=items,
        meta=meta,
        buildings=buildings,
        departments=departments,
        recipients=recipients,
        announcements=sent_announcements,
        selected_category=cat or "",
        is_scoped_manager=(allowed_bids is not None),
    )


@notification_bp.get("/admin/notifications")
@admin_required
def admin_notifications():
    return _render_notifications_center("admin/notifications.html")


@notification_bp.get("/manager/notifications")
@manager_required
def manager_notifications():
    return _render_notifications_center("manager/notifications.html")