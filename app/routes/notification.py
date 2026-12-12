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

from flask import Blueprint, jsonify, request, render_template, abort
from flask_login import current_user

from app.services import notification_service as nsvc
from utils.auth import resident_required, manager_required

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


# --------------------------------------------------------------------------- #
# HTML pages                                                                  #
# --------------------------------------------------------------------------- #

@notification_bp.get("/resident/notifications")
@resident_required
def resident_notifications():
    page, _ = _pages()
    items, meta = nsvc.list_for_user(current_user.id, page=page, per_page=20)
    return render_template("resident/notifications.html",
                           notifications=items, meta=meta)


@notification_bp.get("/manager/notifications")
@manager_required
def manager_notifications():
    page, _ = _pages()
    items, meta = nsvc.list_for_user(current_user.id, page=page, per_page=30)
    return render_template("manager/notifications.html",
                           notifications=items, meta=meta)