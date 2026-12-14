"""
dwellora â€” Phase 3 Authentication & RBAC test suite.

Demo credentials (seeded):
  admin@dwellora.local        / Admin@1234!
  manager@dwellora.local      / Manager@1234!
  carlos.reyes@dwellora.local / Resident@1234!

Fixtures:
  ctx  â€” session-scoped app context for service/model calls
  app      â€” session-scoped app object for creating test clients
  client   â€” function-scoped unauthenticated client
  *_client â€” function-scoped pre-authenticated clients
"""

import uuid
import pytest

from app.extensions import db
from app.models.user import User
from app.models.audit import AuditLog
from app.services.auth_service import (
    authenticate_user,
    create_user,
    deactivate_user,
    activate_user,
    change_password,
    generate_reset_token,
    verify_reset_token,
    reset_password_with_token,
)


def _uid():
    return uuid.uuid4().hex[:8]


def _login(client, email, password, follow=False):
    return client.post(
        "/auth/login",
        data={"email": email, "password": password},
        follow_redirects=follow,
    )


def _logout(client, follow=False):
    return client.get("/auth/logout", follow_redirects=follow)


# =========================================================================== #
# TestLogin                                                                    #
# =========================================================================== #

class TestLogin:

    def test_login_page_loads(self, client):
        r = client.get("/auth/login")
        assert r.status_code == 200
        assert b"Sign In" in r.data or b"sign in" in r.data.lower()

    def test_admin_login_redirects_to_admin_dashboard(self, client):
        r = _login(client, "admin@dwellora.local", "Admin@1234!")
        assert r.status_code == 302
        assert "/admin/dashboard" in r.headers["Location"]

    def test_manager_login_redirects_to_manager_dashboard(self, client):
        r = _login(client, "manager@dwellora.local", "Manager@1234!")
        assert r.status_code == 302
        assert "/manager/dashboard" in r.headers["Location"]

    def test_resident_login_redirects_to_resident_dashboard(self, client):
        r = _login(client, "carlos.reyes@dwellora.local", "Resident@1234!")
        assert r.status_code == 302
        assert "/resident/dashboard" in r.headers["Location"]

    def test_wrong_password_rejected(self, client):
        r = _login(client, "admin@dwellora.local", "WrongPass999!")
        assert r.status_code in (200, 401)
        assert "dashboard" not in r.headers.get("Location", "")

    def test_unknown_email_rejected(self, client):
        r = _login(client, "nobody@nowhere.invalid", "Any@1234!")
        assert r.status_code in (200, 401)
        assert "dashboard" not in r.headers.get("Location", "")

    def test_wrong_password_shows_error_message(self, client):
        r = _login(client, "admin@dwellora.local", "WrongPass!")
        assert r.status_code in (200, 401)
        assert b"Invalid" in r.data

    def test_inactive_user_cannot_login(self, app, ctx):
        email = f"inactive_{_uid()}@dwellora.test"
        u = create_user("Inactive", email, "Test@12345!", "resident")
        uid = u.id
        deactivate_user(uid)

        fresh = app.test_client()
        r = _login(fresh, email, "Test@12345!")
        assert r.status_code in (200, 401)
        assert "dashboard" not in r.headers.get("Location", "")

        u = db.session.get(User, uid)
        if u:
            db.session.delete(u)
            db.session.commit()

    def test_authenticated_user_redirected_away_from_login(self, admin_client):
        r = admin_client.get("/auth/login", follow_redirects=False)
        assert r.status_code == 302
        assert "admin/dashboard" in r.headers["Location"]

    def test_login_switch_clears_existing_session_and_requires_credentials(self, admin_client):
        # Clicking Sign In from the landing page (?switch=1) must clear any
        # existing session and show the login form rather than auto-entering.
        r = admin_client.get("/auth/login?switch=1", follow_redirects=False)
        assert r.status_code == 200
        assert b"Sign in to your account" in r.data
        # Subsequent protected access requires re-authenticating with password
        r_dash = admin_client.get("/admin/dashboard", follow_redirects=False)
        assert r_dash.status_code == 302
        assert "/auth/login" in r_dash.headers["Location"]

    def test_empty_credentials_rejected(self, client):
        r = _login(client, "", "")
        # Either stays on login (200/401) or redirects somewhere that isn't a dashboard
        location = r.headers.get("Location", "")
        assert r.status_code in (200, 401) or "dashboard" not in location


# =========================================================================== #
# TestLogout                                                                   #
# =========================================================================== #

class TestLogout:

    def test_logout_redirects_to_login(self, admin_client):
        r = _logout(admin_client)
        assert r.status_code == 302
        assert "login" in r.headers["Location"]

    def test_after_logout_dashboard_redirects_to_login(self, admin_client):
        _logout(admin_client)
        r = admin_client.get("/admin/dashboard", follow_redirects=False)
        assert r.status_code == 302
        assert "login" in r.headers["Location"]

    def test_logout_without_session_redirects_to_login(self, client):
        r = _logout(client)
        assert r.status_code == 302
        assert "login" in r.headers["Location"]

    def test_manager_session_cleared_after_logout(self, manager_client):
        _logout(manager_client)
        r = manager_client.get("/manager/dashboard", follow_redirects=False)
        assert r.status_code == 302
        assert "login" in r.headers["Location"]


# =========================================================================== #
# TestRBAC                                                                     #
# =========================================================================== #

class TestRBAC:

    def test_unauth_admin_dashboard_redirects(self, client):
        r = client.get("/admin/dashboard", follow_redirects=False)
        assert r.status_code == 302
        assert "login" in r.headers["Location"]

    def test_unauth_manager_dashboard_redirects(self, client):
        r = client.get("/manager/dashboard", follow_redirects=False)
        assert r.status_code == 302
        assert "login" in r.headers["Location"]

    def test_unauth_resident_dashboard_redirects(self, client):
        r = client.get("/resident/dashboard", follow_redirects=False)
        assert r.status_code == 302
        assert "login" in r.headers["Location"]

    def test_unauth_admin_users_redirects(self, client):
        r = client.get("/admin/users", follow_redirects=False)
        assert r.status_code == 302
        assert "login" in r.headers["Location"]

    def test_admin_accesses_admin_dashboard(self, admin_client):
        assert admin_client.get("/admin/dashboard").status_code == 200

    def test_admin_accesses_admin_users(self, admin_client):
        assert admin_client.get("/admin/users").status_code == 200

    def test_admin_accesses_manager_dashboard(self, admin_client):
        assert admin_client.get("/manager/dashboard").status_code == 200

    def test_admin_accesses_resident_dashboard(self, admin_client):
        assert admin_client.get("/resident/dashboard").status_code == 200

    def test_manager_accesses_manager_dashboard(self, manager_client):
        assert manager_client.get("/manager/dashboard").status_code == 200

    def test_manager_blocked_from_admin_dashboard(self, manager_client):
        assert manager_client.get("/admin/dashboard").status_code == 403

    def test_manager_blocked_from_admin_users(self, manager_client):
        assert manager_client.get("/admin/users").status_code == 403

    def test_manager_blocked_from_admin_create_user(self, manager_client):
        assert manager_client.get("/admin/users/create").status_code == 403

    def test_manager_accesses_resident_dashboard(self, manager_client):
        assert manager_client.get("/resident/dashboard").status_code == 200

    def test_resident_accesses_resident_dashboard(self, resident_client):
        assert resident_client.get("/resident/dashboard").status_code == 200

    def test_resident_blocked_from_admin_dashboard(self, resident_client):
        assert resident_client.get("/admin/dashboard").status_code == 403

    def test_resident_blocked_from_manager_dashboard(self, resident_client):
        assert resident_client.get("/manager/dashboard").status_code == 403

    def test_resident_blocked_from_admin_users(self, resident_client):
        assert resident_client.get("/admin/users").status_code == 403


# =========================================================================== #
# TestAdminUserManagement                                                      #
# =========================================================================== #

class TestAdminUserManagement:

    def test_user_list_contains_known_email(self, admin_client):
        r = admin_client.get("/admin/users")
        assert r.status_code == 200
        assert b"admin@dwellora.local" in r.data

    def test_user_detail_loads(self, admin_client, ctx):
        u = User.query.filter_by(email="admin@dwellora.local").first()
        uid = u.id
        r = admin_client.get(f"/admin/users/{uid}")
        assert r.status_code == 200
        assert b"admin@dwellora.local" in r.data

    def test_user_detail_404_for_missing(self, admin_client):
        assert admin_client.get("/admin/users/99999").status_code == 404

    def test_create_user_page_loads(self, admin_client):
        assert admin_client.get("/admin/users/create").status_code == 200

    def test_admin_creates_new_user(self, admin_client, ctx):
        email = f"newuser_{_uid()}@dwellora.test"
        r = admin_client.post(
            "/admin/users/create",
            data={"full_name": "New Test User", "email": email,
                  "password": "NewUser@1234", "role": "resident"},
            follow_redirects=False,
        )
        assert r.status_code == 302
        assert "/admin/users/" in r.headers["Location"]
        u = User.query.filter_by(email=email).first()
        assert u is not None
        db.session.delete(u)
        db.session.commit()

    def test_toggle_deactivates_user(self, admin_client, ctx):
        email = f"toggle_{_uid()}@dwellora.test"
        u = create_user("Toggle User", email, "Toggle@1234!", "resident")
        uid = u.id
        r = admin_client.post(f"/admin/users/{uid}/toggle-active",
                               data={}, follow_redirects=False)
        assert r.status_code == 302
        db.session.expire_all()
        u = db.session.get(User, uid)
        assert u.is_active is False
        db.session.delete(u)
        db.session.commit()

    def test_admin_cannot_deactivate_self(self, admin_client, ctx):
        uid = User.query.filter_by(email="admin@dwellora.local").first().id
        admin_client.post(f"/admin/users/{uid}/toggle-active",
                           data={}, follow_redirects=True)
        db.session.expire_all()
        u = db.session.get(User, uid)
        assert u.is_active is True


# =========================================================================== #
# TestPasswordSecurity                                                         #
# =========================================================================== #

class TestPasswordSecurity:

    def test_passwords_stored_as_argon2(self, ctx):
        u = User.query.filter_by(email="admin@dwellora.local").first()
        assert u.password_hash != "Admin@1234!"
        assert u.password_hash.startswith("$argon2")

    def test_correct_password_verifies(self, ctx):
        u = User.query.filter_by(email="admin@dwellora.local").first()
        assert u.check_password("Admin@1234!") is True

    def test_wrong_password_fails(self, ctx):
        u = User.query.filter_by(email="admin@dwellora.local").first()
        assert u.check_password("WrongPassword") is False

    def test_password_min_length_enforced(self, ctx):
        u = User.query.filter_by(email="admin@dwellora.local").first()
        with pytest.raises(ValueError, match="8 characters"):
            u.set_password("short")

    def test_service_change_password_success(self, ctx):
        email = f"chpw_{_uid()}@dwellora.test"
        u = create_user("Change PW", email, "OldPass@1234", "resident")
        uid = u.id
        change_password(uid, "OldPass@1234", "NewPass@5678")
        db.session.expire_all()
        u = db.session.get(User, uid)
        assert u.check_password("NewPass@5678") is True
        assert u.check_password("OldPass@1234") is False
        db.session.delete(u)
        db.session.commit()

    def test_service_change_password_wrong_old_raises(self, ctx):
        email = f"wrongpw_{_uid()}@dwellora.test"
        u = create_user("Wrong Old", email, "Correct@1234", "resident")
        uid = u.id
        with pytest.raises(ValueError, match="incorrect"):
            change_password(uid, "WrongOld@1234", "NewPass@5678")
        db.session.rollback()
        u = db.session.get(User, uid)
        db.session.delete(u)
        db.session.commit()

    def test_change_password_page_requires_auth(self, client):
        r = client.get("/auth/change-password", follow_redirects=False)
        assert r.status_code == 302
        assert "login" in r.headers["Location"]

    def test_change_password_page_loads_when_authenticated(self, resident_client):
        assert resident_client.get("/auth/change-password").status_code == 200

    def test_change_password_form_success(self, app, ctx):
        email = f"formpw_{_uid()}@dwellora.test"
        u = create_user("Form PW", email, "FormOld@1234", "resident")
        uid = u.id
        db.session.commit()

        fresh = app.test_client()
        _login(fresh, email, "FormOld@1234")
        r = fresh.post(
            "/auth/change-password",
            data={"old_password": "FormOld@1234",
                  "new_password": "FormNew@5678",
                  "confirm_password": "FormNew@5678"},
            follow_redirects=False,
        )
        assert r.status_code == 302

        db.session.expire_all()
        u = db.session.get(User, uid)
        assert u.check_password("FormNew@5678") is True
        db.session.delete(u)
        db.session.commit()

    def test_change_password_mismatch_shows_error(self, app, ctx):
        email = f"mismatch_{_uid()}@dwellora.test"
        u = create_user("Mismatch PW", email, "Mismatch@1234", "resident")
        uid = u.id
        db.session.commit()

        fresh = app.test_client()
        _login(fresh, email, "Mismatch@1234")
        r = fresh.post(
            "/auth/change-password",
            data={"old_password": "Mismatch@1234",
                  "new_password": "NewPass@5678",
                  "confirm_password": "DifferentPass@9999"},
            follow_redirects=True,
        )
        assert r.status_code == 200
        assert b"not match" in r.data or b"mismatch" in r.data.lower()

        db.session.expire_all()
        u = db.session.get(User, uid)
        db.session.delete(u)
        db.session.commit()


# =========================================================================== #
# TestPasswordReset                                                            #
# =========================================================================== #

class TestPasswordReset:

    def test_forgot_password_page_loads(self, client):
        assert client.get("/auth/forgot-password").status_code == 200

    def test_reset_token_for_known_email(self, ctx):
        token = generate_reset_token("admin@dwellora.local")
        assert token is not None and len(token) > 20

    def test_reset_token_none_for_unknown_email(self, ctx):
        assert generate_reset_token("nobody@nowhere.invalid") is None

    def test_valid_token_resolves_to_correct_user(self, ctx):
        token = generate_reset_token("manager@dwellora.local")
        user = verify_reset_token(token)
        assert user is not None
        assert user.email == "manager@dwellora.local"

    def test_garbage_token_returns_none(self, ctx):
        assert verify_reset_token("not.a.real.token") is None

    def test_tampered_token_returns_none(self, ctx):
        token = generate_reset_token("admin@dwellora.local")
        tampered = token[:-5] + "XXXXX"
        assert verify_reset_token(tampered) is None

    def test_reset_bad_token_redirects(self, client):
        r = client.get("/auth/reset-password/badtoken", follow_redirects=False)
        assert r.status_code == 302
        assert "forgot-password" in r.headers["Location"]

    def test_full_reset_flow(self, app, ctx):
        email = f"resetflow_{_uid()}@dwellora.test"
        u = create_user("Reset Flow", email, "Before@1234!", "resident")
        uid = u.id
        token = generate_reset_token(email)
        db.session.commit()

        fresh = app.test_client()
        assert fresh.get(f"/auth/reset-password/{token}").status_code == 200

        r = fresh.post(
            f"/auth/reset-password/{token}",
            data={"password": "After@5678!", "confirm_password": "After@5678!"},
            follow_redirects=False,
        )
        assert r.status_code == 302
        assert "login" in r.headers["Location"]

        fresh2 = app.test_client()
        r = _login(fresh2, email, "After@5678!")
        assert r.status_code == 302
        assert "resident/dashboard" in r.headers["Location"]

        db.session.expire_all()
        u = db.session.get(User, uid)
        db.session.delete(u)
        db.session.commit()

    def test_forgot_password_post_shows_flash(self, client):
        r = client.post(
            "/auth/forgot-password",
            data={"email": "admin@dwellora.local"},
            follow_redirects=True,
        )
        assert r.status_code == 200
        assert b"reset" in r.data.lower() or b"link" in r.data.lower()

    def test_forgot_password_unknown_email_safe(self, client):
        r = client.post(
            "/auth/forgot-password",
            data={"email": "nobody@nowhere.invalid"},
            follow_redirects=True,
        )
        assert r.status_code == 200


# =========================================================================== #
# TestRecordIsolation                                                          #
# =========================================================================== #

class TestRecordIsolation:

    def test_resident_dashboard_shows_own_first_name(self, app):
        """Carlos should see 'Carlos' on his own dashboard."""
        fresh = app.test_client()
        _login(fresh, "carlos.reyes@dwellora.local", "Resident@1234!")
        r = fresh.get("/resident/dashboard")
        assert r.status_code == 200
        assert b"Carlos" in r.data

    def test_resident_dashboard_does_not_show_other_emails(self, app):
        fresh = app.test_client()
        _login(fresh, "carlos.reyes@dwellora.local", "Resident@1234!")
        html = fresh.get("/resident/dashboard").data.decode()
        assert "diana.patel@dwellora.local" not in html
        assert "ethan.okafor@dwellora.local" not in html

    def test_service_inactive_user_not_authenticated(self, ctx):
        email = f"inactive2_{_uid()}@dwellora.test"
        u = create_user("Isol Inactive", email, "Test@12345!", "resident")
        uid = u.id
        deactivate_user(uid)
        result = authenticate_user(email, "Test@12345!")
        assert result is None
        db.session.expire_all()
        u = db.session.get(User, uid)
        db.session.delete(u)
        db.session.commit()

    def test_authenticate_service_wrong_password_returns_none(self, ctx):
        assert authenticate_user("admin@dwellora.local", "WrongPassword") is None

    def test_authenticate_service_correct_credentials(self, ctx):
        u = authenticate_user("admin@dwellora.local", "Admin@1234!")
        assert u is not None
        assert u.email == "admin@dwellora.local"

    def test_admin_user_list_shows_all_users(self, admin_client):
        r = admin_client.get("/admin/users")
        assert r.status_code == 200
        assert b"admin@dwellora.local" in r.data


# =========================================================================== #
# TestAuditLog                                                                 #
# =========================================================================== #

class TestAuditLog:

    def test_successful_login_creates_audit_entry(self, app, ctx):
        email = f"auditok_{_uid()}@dwellora.test"
        u = create_user("Audit OK", email, "Audit@1234!", "resident")
        uid = u.id
        db.session.commit()

        before = AuditLog.query.filter(
            AuditLog.action == "login",
            AuditLog.description.contains(email),
        ).count()

        fresh = app.test_client()
        _login(fresh, email, "Audit@1234!")

        db.session.expire_all()
        after = AuditLog.query.filter(
            AuditLog.action == "login",
            AuditLog.description.contains(email),
        ).count()
        assert after > before

        u = db.session.get(User, uid)
        db.session.delete(u)
        db.session.commit()

    def test_failed_login_creates_audit_entry(self, app, ctx):
        bad_email = f"auditfail_{_uid()}@dwellora.test"
        before = AuditLog.query.filter(
            AuditLog.action == "login_failed",
            AuditLog.description.contains(bad_email),
        ).count()

        fresh = app.test_client()
        _login(fresh, bad_email, "BadPass@1!")

        db.session.expire_all()
        after = AuditLog.query.filter(
            AuditLog.action == "login_failed",
            AuditLog.description.contains(bad_email),
        ).count()
        assert after > before

    def test_logout_creates_audit_entry(self, app, ctx):
        email = f"auditlogout_{_uid()}@dwellora.test"
        u = create_user("Audit Logout", email, "Audit@1234!", "resident")
        uid = u.id
        db.session.commit()

        fresh = app.test_client()
        _login(fresh, email, "Audit@1234!")

        before = AuditLog.query.filter(
            AuditLog.action == "logout",
            AuditLog.description.contains(email),
        ).count()

        _logout(fresh)

        db.session.expire_all()
        after = AuditLog.query.filter(
            AuditLog.action == "logout",
            AuditLog.description.contains(email),
        ).count()
        assert after > before

        u = db.session.get(User, uid)
        db.session.delete(u)
        db.session.commit()

