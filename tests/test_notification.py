"""
dwellora — Phase 21 Notification system tests.
"""

import uuid
import pytest
from datetime import timedelta

from app.extensions import db
from app.models.notification import Notification
from app.models.user import User
from app.models.employee import Employee
from app.services import notification_service as nsvc


def uid():
    return uuid.uuid4().hex[:8]


def _make_user(role="resident"):
    u = User(full_name=f"U{uid()}", email=f"u{uid()}@t.com", role=role)
    u.set_password("Test@12345!")
    db.session.add(u); db.session.flush(); return u


def _make_employee(user=None):
    if user is None:
        user = _make_user()
    e = Employee(user_id=user.id, employee_code=f"E{uid()[:6]}",
                 full_name=user.full_name, gender="male")
    db.session.add(e); db.session.commit(); return e


def _cleanup(*objs):
    for o in objs:
        try: db.session.delete(o)
        except Exception: pass
    try: db.session.commit()
    except Exception: db.session.rollback()


class TestNotifyService:

    def test_notify_creates_notification(self, ctx):
        u = _make_user()
        n = nsvc.notify(u.id, "Test Title", "Test message", notif_type="general")
        assert n is not None
        assert n.is_read is False
        _cleanup(n, u)

    def test_notify_dedup_blocked(self, ctx):
        u = _make_user()
        n1 = nsvc.notify(u.id, "Same Title", "msg", notif_type="general", dedup_hours=24)
        n2 = nsvc.notify(u.id, "Same Title", "msg", notif_type="general", dedup_hours=24)
        assert n2 is None   # duplicate blocked
        _cleanup(n1, u)

    def test_notify_no_dedup_when_zero(self, ctx):
        u = _make_user()
        n1 = nsvc.notify(u.id, "X", "m", dedup_hours=0)
        n2 = nsvc.notify(u.id, "X", "m", dedup_hours=0)
        assert n1 is not None and n2 is not None
        _cleanup(n1, n2, u)

    def test_notify_many(self, ctx):
        u1 = _make_user(); u2 = _make_user()
        count = nsvc.notify_many([u1.id, u2.id], "Bulk", "msg", dedup_hours=0)
        assert count == 2
        _cleanup(u1, u2)

    def test_list_for_user(self, ctx):
        u = _make_user()
        n = nsvc.notify(u.id, "List Test", "msg", dedup_hours=0)
        items, meta = nsvc.list_for_user(u.id)
        assert any(x["id"] == n.id for x in items)
        _cleanup(n, u)

    def test_unread_count(self, ctx):
        u = _make_user()
        n = nsvc.notify(u.id, "Unread", "msg", dedup_hours=0)
        count = nsvc.unread_count(u.id)
        assert count >= 1
        _cleanup(n, u)

    def test_mark_read_one(self, ctx):
        u = _make_user()
        n = nsvc.notify(u.id, "Mark1", "msg", dedup_hours=0)
        nsvc.mark_read(u.id, n.id)
        db.session.expire_all()
        assert db.session.get(Notification, n.id).is_read is True
        _cleanup(n, u)

    def test_mark_read_all(self, ctx):
        u = _make_user()
        n1 = nsvc.notify(u.id, "MR1", "m", dedup_hours=0)
        n2 = nsvc.notify(u.id, "MR2", "m", dedup_hours=0)
        updated = nsvc.mark_read(u.id)
        assert updated >= 2
        _cleanup(n1, n2, u)

    def test_delete_notification(self, ctx):
        u = _make_user()
        n = nsvc.notify(u.id, "Del", "m", dedup_hours=0)
        nid = n.id
        ok = nsvc.delete_notification(u.id, nid)
        assert ok is True
        assert db.session.get(Notification, nid) is None
        _cleanup(u)

    def test_delete_wrong_user_fails(self, ctx):
        u1 = _make_user(); u2 = _make_user()
        n  = nsvc.notify(u1.id, "X", "m", dedup_hours=0)
        ok = nsvc.delete_notification(u2.id, n.id)
        assert ok is False
        _cleanup(n, u1, u2)


class TestEventHelpers:

    def test_on_allocation_created(self, ctx):
        u = _make_user(); e = _make_employee(u)
        before = Notification.query.filter_by(user_id=u.id, notif_type="allocation").count()
        nsvc.on_allocation_created(e.id, 1, "Alpha Tower", "101")
        db.session.expire_all()
        after = Notification.query.filter_by(user_id=u.id, notif_type="allocation").count()
        assert after > before
        _cleanup(e, u)

    def test_on_maintenance_raised(self, ctx):
        u = _make_user(); e = _make_employee(u)
        before = Notification.query.filter_by(user_id=u.id, notif_type="maintenance").count()
        nsvc.on_maintenance_raised(e.id, 99, "electrical")
        db.session.expire_all()
        after = Notification.query.filter_by(user_id=u.id, notif_type="maintenance").count()
        assert after > before
        _cleanup(e, u)

    def test_on_statement_generated(self, ctx):
        u = _make_user(); e = _make_employee(u)
        nsvc.on_statement_generated(e.id, 5, "2025-06", "1200.00")
        db.session.expire_all()
        n = Notification.query.filter_by(
            user_id=u.id, notif_type="billing"
        ).order_by(Notification.id.desc()).first()
        assert n is not None
        _cleanup(e, u)

    def test_on_visa_expiry(self, ctx):
        u = _make_user(); e = _make_employee(u)
        nsvc.on_visa_expiry_approaching(e.id, 15, "2025-06-01")
        db.session.expire_all()
        n = Notification.query.filter_by(user_id=u.id, notif_type="document").first()
        assert n is not None
        _cleanup(e, u)

    def test_sms_mock_mode(self, ctx):
        result = nsvc.send_sms("+1-555-0101", "Test SMS from dwellora")
        assert result is True


class TestNotificationAPI:

    def test_resident_can_list_notifications(self, resident_client):
        r = resident_client.get("/api/notifications")
        assert r.status_code == 200
        assert "notifications" in r.get_json()

    def test_unread_count_endpoint(self, resident_client):
        r = resident_client.get("/api/notifications/count")
        assert r.status_code == 200
        assert "unread" in r.get_json()

    def test_read_all_endpoint(self, resident_client):
        r = resident_client.post("/api/notifications/read-all")
        assert r.status_code == 200
        assert "updated" in r.get_json()

    def test_unauthenticated_blocked(self, client):
        r = client.get("/api/notifications")
        assert r.status_code in (302, 401)

    def test_resident_notification_page_loads(self, resident_client):
        assert resident_client.get("/resident/notifications").status_code == 200

    def test_manager_notification_page_loads(self, manager_client):
        # manager_required: admin or manager role passes
        r = manager_client.get("/manager/notifications")
        assert r.status_code == 200

    def test_notification_sidebar_resident(self, resident_client):
        r = resident_client.get("/resident/dashboard")
        assert b"Notifications" in r.data

    def test_notification_sidebar_manager(self, manager_client):
        r = manager_client.get("/manager/dashboard")
        assert b"Notifications" in r.data

    def test_admin_and_manager_create_announcement_pages(self, app, ctx):
        from flask import g as _flask_g

        def _login_client(email, pwd):
            _flask_g.pop("_login_user", None)
            c = app.test_client()
            c.post("/auth/login", data={"email": email, "password": pwd}, follow_redirects=False)
            _flask_g.pop("_login_user", None)
            return c

        c_admin = _login_client("admin@dwellora.local", "Admin@1234!")
        r_admin = c_admin.get("/admin/notifications")
        assert r_admin.status_code == 200
        assert b"Create Announcement" in r_admin.data
        assert b"adminSidebar" in r_admin.data

        c_mgr = _login_client("manager@dwellora.local", "Manager@1234!")
        r_mgr = c_mgr.get("/manager/notifications")
        assert r_mgr.status_code == 200
        assert b"Create Announcement" in r_mgr.data
        assert b"managerSidebar" in r_mgr.data

        _flask_g.pop("_login_user", None)
        assert c_mgr.get("/admin/notifications").status_code == 403

        c_res = _login_client("carlos.reyes@dwellora.local", "Resident@1234!")
        _flask_g.pop("_login_user", None)
        assert c_res.get("/admin/notifications").status_code == 403

    def test_general_announcement_delivers_in_app_and_email(self, app, ctx):
        from unittest.mock import patch
        from flask import g as _flask_g
        from app.models.announcement import Announcement, AnnouncementReceipt

        u_res = _make_user("resident")
        e_res = _make_employee(u_res)
        db.session.commit()

        _flask_g.pop("_login_user", None)
        c_admin = app.test_client()
        c_admin.post("/auth/login", data={"email": "admin@dwellora.local", "password": "Admin@1234!"})
        _flask_g.pop("_login_user", None)

        email_calls = []

        def _fake_batch(messages):
            email_calls.extend(messages)
            return {m["to"].lower(): True for m in messages}

        with patch("app.services.notification_service.send_email_batch", side_effect=_fake_batch):
            r = c_admin.post(
                "/api/announcements",
                json={
                    "title": "Water Tank Cleaning",
                    "message": "Water will be off between 2 PM and 4 PM today.",
                    "category": "general",
                    "priority": "important",
                    "target_audience": "all_residents",
                    "send_now": True,
                },
            )
        assert r.status_code == 201
        ann = r.get_json()
        assert ann["stats"]["email_sent_count"] >= 1
        matched = [m for m in email_calls if m["to"] == u_res.email]
        assert len(matched) == 1
        assert "Water Tank Cleaning" in matched[0]["subject"]
        assert "Water will be off between 2 PM and 4 PM today." in matched[0]["text"]
        assert "IMPORTANT" in matched[0]["text"]
        assert "Water will be off between 2 PM and 4 PM today." in (matched[0]["html"] or "")

        # Resident sees it on /resident/notifications and /resident/dashboard
        _flask_g.pop("_login_user", None)
        c_res = app.test_client()
        c_res.post("/auth/login", data={"email": u_res.email, "password": "Test@12345!"})
        _flask_g.pop("_login_user", None)
        r_notif = c_res.get("/resident/notifications")
        assert r_notif.status_code == 200
        assert b"Water Tank Cleaning" in r_notif.data

        _flask_g.pop("_login_user", None)
        r_dash = c_res.get("/resident/dashboard")
        assert r_dash.status_code == 200
        assert b"Water Tank Cleaning" in r_dash.data

        # Cleanup
        AnnouncementReceipt.query.filter_by(announcement_id=ann["id"]).delete()
        Notification.query.filter_by(user_id=u_res.id).delete()
        ann_obj = db.session.get(Announcement, ann["id"])
        _cleanup(ann_obj, e_res, u_res)

    def test_gmail_smtp_send_email_with_mocked_smtp(self, app, monkeypatch):
        import smtplib

        sent_msgs = []
        events = []

        class _FakeSMTP:
            def __init__(self, host, port, timeout=15):
                events.append(("init", host, port))
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def ehlo(self):
                events.append(("ehlo",))
            def starttls(self):
                events.append(("starttls",))
            def login(self, user, password):
                events.append(("login", user, password))
            def send_message(self, msg):
                sent_msgs.append(msg)

        monkeypatch.setenv("EMAIL_PROVIDER", "gmail")
        monkeypatch.setenv("SMTP_HOST", "smtp.gmail.com")
        monkeypatch.setenv("SMTP_PORT", "587")
        monkeypatch.setenv("SMTP_USER", "housing@dwellora.test")
        monkeypatch.setenv("SMTP_APP_PASSWORD", "abcd efgh ijkl mnop")
        monkeypatch.setenv("SMTP_FROM_NAME", "dwellora Team")
        monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)

        with app.app_context():
            monkeypatch.setitem(app.config, "TESTING", False)
            results = nsvc.send_email_batch([
                {
                    "to": "resident1@dwellora.test",
                    "subject": "[dwellora] Fire Drill Notice",
                    "text": "Building: Building A\nFire drill tomorrow at 10 AM.",
                    "html": "<p>Building: Building A<br>Fire drill tomorrow at 10 AM.</p>",
                },
                {
                    "to": "resident2@dwellora.test",
                    "subject": "[dwellora] Fire Drill Notice",
                    "text": "Building: Building B\nFire drill tomorrow at 10 AM.",
                    "html": "<p>Building: Building B<br>Fire drill tomorrow at 10 AM.</p>",
                },
            ])

        assert results == {
            "resident1@dwellora.test": True,
            "resident2@dwellora.test": True,
        }
        assert ("init", "smtp.gmail.com", 587) in events
        assert ("starttls",) in events
        # Spaces stripped from 16-char Google App Password; single SMTP login for the batch
        assert events.count(("login", "housing@dwellora.test", "abcdefghijklmnop")) == 1
        assert len(sent_msgs) == 2
        assert sent_msgs[0]["Subject"] == "[dwellora] Fire Drill Notice"
        assert "Building A" in sent_msgs[0].get_body(preferencelist=("plain",)).get_content()
        assert "Building A" in sent_msgs[0].get_body(preferencelist=("html",)).get_content()
