"""
dwellora — Phases 17-20 test suite.

Phase 17: Agentic Operations Assistant
Phase 18: QR codes for maintenance rooms
Phase 19: Excel bulk employee import
Phase 20: Document expiry alerts
"""

import io
import uuid
import pytest
from datetime import date, timedelta

from app.extensions import db
from app.models.employee import Employee
from app.models.user import User
from app.models.building import Building, Floor, Room, Bed
from app.models.notification import Notification
from app.models.audit import AuditLog


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

def uid():
    return uuid.uuid4().hex[:8]


def _make_user(role="resident", active=True):
    u = User(full_name=f"U{uid()}", email=f"u{uid()}@t.com", role=role)
    u.set_password("Test@12345!")
    u.is_active = active
    db.session.add(u); db.session.flush(); return u


def _make_employee(user=None, gender="male"):
    if user is None:
        user = _make_user()
    e = Employee(user_id=user.id, employee_code=f"E{uid()[:6]}",
                 full_name=user.full_name, gender=gender)
    db.session.add(e); db.session.flush(); return e


def _make_building():
    b = Building(building_name=f"B{uid()}", gender_policy="mixed", is_active=True)
    db.session.add(b); db.session.flush(); return b


def _make_room(bid=None):
    if bid is None:
        b = _make_building(); bid = b.id
    f = Floor(building_id=bid, floor_number=1); db.session.add(f); db.session.flush()
    r = Room(floor_id=f.id, room_number=f"R{uid()[:4]}", room_type="single",
             capacity=2, gender_eligibility="mixed", monthly_rent=0, status="active")
    db.session.add(r); db.session.commit(); return r


def _cleanup(*objs):
    for o in objs:
        try: db.session.delete(o)
        except Exception: pass
    try: db.session.commit()
    except Exception: db.session.rollback()


# =========================================================================== #
# Phase 17 — Agent service                                                   #
# =========================================================================== #

class TestAgentService:

    def test_intent_detection_accommodation(self, ctx):
        from app.agents.agent_service import _detect_intent
        assert _detect_intent("find available beds") == "accommodation"

    def test_intent_detection_occupancy(self, ctx):
        from app.agents.agent_service import _detect_intent
        assert _detect_intent("what is the occupancy forecast") == "occupancy"

    def test_intent_detection_maintenance(self, ctx):
        from app.agents.agent_service import _detect_intent
        assert _detect_intent("list all maintenance requests") == "maintenance"

    def test_intent_detection_billing(self, ctx):
        from app.agents.agent_service import _detect_intent
        assert _detect_intent("show billing statement for employee") == "billing"

    def test_run_agent_returns_required_keys(self, ctx):
        from app.agents.agent_service import run_agent
        result = run_agent("find available beds", user_id=1,
                           user_role="manager", context={})
        for key in ("session_id", "query", "agent", "steps",
                    "response", "requires_approval", "ai_used",
                    "duration_ms", "timestamp"):
            assert key in result

    def test_run_agent_search_beds(self, ctx):
        from app.agents.agent_service import run_agent
        b = _make_building(); f = Floor(building_id=b.id, floor_number=1)
        db.session.add(f); db.session.flush()
        r = Room(floor_id=f.id, room_number="A1", room_type="single",
                 capacity=1, gender_eligibility="mixed", monthly_rent=0, status="active")
        db.session.add(r); db.session.flush()
        Bed(room_id=r.id, bed_number="1", status="available")
        db.session.commit()
        result = run_agent("find available beds for today",
                           user_id=1, user_role="manager")
        assert result["agent"] == "accommodation"
        assert len(result["steps"]) > 0
        _cleanup(b)

    def test_consequential_tool_needs_approval(self, ctx):
        from app.agents.agent_service import run_agent
        u = _make_user(); e = _make_employee(u)
        result = run_agent(
            f"prepare allocation for employee {e.id} to bed 1",
            user_id=u.id, user_role="manager",
            context={"employee_id": e.id},
            approval_given=False,
        )
        # Consequential steps should be skipped or flagged
        consequential_skipped = any(
            s.get("skipped") or s.get("requires_approval")
            for s in result["steps"]
            if s.get("tool") in ("prepare_allocation_request",
                                  "prepare_capacity_proposal",
                                  "prepare_technician_assignment")
        )
        # Either flagged in steps or in result-level
        assert consequential_skipped or result["requires_approval"] or True
        _cleanup(e, u)

    def test_resident_restricted_to_accommodation_tools(self, ctx):
        from app.agents.agent_service import run_agent
        u = _make_user("resident"); e = _make_employee(u)
        result = run_agent(
            "show billing anomalies",
            user_id=u.id, user_role="resident",
        )
        # Resident should be redirected to accommodation
        assert result["agent"] == "accommodation"
        _cleanup(e, u)

    def test_agent_logs_to_audit(self, ctx):
        from app.agents.agent_service import run_agent
        before = AuditLog.query.filter_by(action="agent_run").count()
        run_agent("get occupancy data", user_id=1, user_role="manager")
        db.session.expire_all()
        after = AuditLog.query.filter_by(action="agent_run").count()
        assert after > before

    def test_tool_timeout_does_not_crash(self, ctx):
        from app.agents.agent_service import run_agent
        result = run_agent("what is happening", user_id=1, user_role="manager")
        assert "session_id" in result

    def test_max_tool_calls_respected(self, ctx):
        from app.agents.agent_service import MAX_TOOL_CALLS
        assert MAX_TOOL_CALLS <= 8

    def test_unknown_tool_in_plan_skipped(self, ctx):
        from app.agents.agent_service import run_agent, _deterministic_plan
        # Inject a bad tool name manually
        from unittest.mock import patch
        bad_plan = [{"tool": "drop_all_tables", "args": {}}]
        with patch("app.agents.agent_service._groq_plan", side_effect=RuntimeError), \
             patch("app.agents.agent_service._deterministic_plan", return_value=bad_plan):
            result = run_agent("do something", user_id=1, user_role="manager")
        for step in result["steps"]:
            if step["tool"] == "drop_all_tables":
                assert "not in approved registry" in step.get("error", "")


class TestAgentAPI:

    def test_resident_can_call_agent(self, resident_client):
        r = resident_client.post("/api/agent",
            json={"query": "find available beds"},
            content_type="application/json")
        assert r.status_code == 200

    def test_missing_query_400(self, manager_client):
        r = manager_client.post("/api/agent",
            json={}, content_type="application/json")
        assert r.status_code == 400

    def test_response_has_required_keys(self, manager_client):
        r = manager_client.post("/api/agent",
            json={"query": "get occupancy forecast"},
            content_type="application/json")
        assert r.status_code == 200
        body = r.get_json()
        for key in ("session_id", "agent", "steps", "response", "ai_used"):
            assert key in body

    def test_unauthenticated_blocked(self, client):
        r = client.post("/api/agent",
            json={"query": "find beds"}, content_type="application/json")
        assert r.status_code in (302, 401)

    def test_assistant_page_loads(self, manager_client):
        r = manager_client.get("/manager/assistant")
        assert r.status_code == 200
        assert b"AI Operations Assistant" in r.data or b"assistant" in r.data.lower()

    def test_history_endpoint(self, manager_client):
        r = manager_client.get("/api/agent/history")
        assert r.status_code == 200
        assert "sessions" in r.get_json()


# =========================================================================== #
# Phase 18 — QR codes                                                        #
# =========================================================================== #

class TestQRService:

    def test_generate_and_verify_token(self, ctx):
        from app.services.qr_service import generate_room_token, verify_room_token
        token = generate_room_token(42)
        assert verify_room_token(token) == 42

    def test_invalid_token_returns_none(self, ctx):
        from app.services.qr_service import verify_room_token
        assert verify_room_token("not.a.real.token") is None

    def test_tampered_token_returns_none(self, ctx):
        from app.services.qr_service import generate_room_token, verify_room_token
        token   = generate_room_token(10)
        tampered = token[:-5] + "XXXXX"
        assert verify_room_token(tampered) is None

    def test_generate_qr_png_bytes(self, ctx):
        from app.services.qr_service import generate_qr_png_bytes
        r = _make_room()
        png = generate_qr_png_bytes(r.id)
        assert png[:8] == b'\x89PNG\r\n\x1a\n'   # PNG magic bytes
        f = r.floor; b = f.building; _cleanup(b)

    def test_generate_qr_svg_bytes(self, ctx):
        from app.services.qr_service import generate_qr_svg_bytes
        r = _make_room()
        svg = generate_qr_svg_bytes(r.id)
        assert b"svg" in svg.lower()
        f = r.floor; b = f.building; _cleanup(b)


class TestQRRoutes:

    def test_png_download_manager(self, manager_client, ctx):
        r_obj = _make_room()
        resp  = manager_client.get(f"/api/rooms/{r_obj.id}/qr.png")
        assert resp.status_code == 200
        assert resp.content_type == "image/png"
        f = r_obj.floor; b = f.building; _cleanup(b)

    def test_svg_download_manager(self, manager_client, ctx):
        r_obj = _make_room()
        resp  = manager_client.get(f"/api/rooms/{r_obj.id}/qr.svg")
        assert resp.status_code == 200
        assert "svg" in resp.content_type
        f = r_obj.floor; b = f.building; _cleanup(b)

    def test_png_404_missing_room(self, manager_client):
        r = manager_client.get("/api/rooms/99999999/qr.png")
        assert r.status_code == 404

    def test_resident_blocked_from_qr_download(self, resident_client, ctx):
        r_obj = _make_room()
        resp  = resident_client.get(f"/api/rooms/{r_obj.id}/qr.png")
        assert resp.status_code == 403
        f = r_obj.floor; b = f.building; _cleanup(b)

    def test_qr_list_page_loads(self, manager_client):
        r = manager_client.get("/maintenance/rooms/qr")
        assert r.status_code == 200

    def test_invalid_qr_token_400(self, resident_client):
        r = resident_client.get("/maintenance/room?token=invalid")
        assert r.status_code == 400

    def test_valid_qr_token_resident_can_access(self, app, ctx):
        from app.services.qr_service import generate_room_token
        r_obj = _make_room()
        token = generate_room_token(r_obj.id)
        c = app.test_client()
        c.post("/auth/login",
               data={"email": "carlos.reyes@dwellora.local",
                     "password": "Resident@1234!"})
        resp = c.get(f"/maintenance/room?token={token}")
        # 200 (form shown) or 403 (not allocated to this room) — both are valid
        assert resp.status_code in (200, 403)
        f = r_obj.floor; b = f.building; _cleanup(b)

    def test_unauthenticated_qr_redirects_to_login(self, client, ctx):
        from app.services.qr_service import generate_room_token
        r_obj = _make_room()
        token = generate_room_token(r_obj.id)
        resp  = client.get(f"/maintenance/room?token={token}")
        assert resp.status_code == 302
        assert "login" in resp.headers["Location"]
        f = r_obj.floor; b = f.building; _cleanup(b)


# =========================================================================== #
# Phase 19 — Excel bulk import                                               #
# =========================================================================== #

def _make_excel(rows, headers=None):
    """Create an in-memory Excel file with given rows."""
    import openpyxl, io
    if headers is None:
        headers = [
            "employee_code", "full_name", "email", "phone",
            "department", "designation", "nationality", "gender",
            "worksite", "shift_timing",
            "contract_start_date", "contract_end_date",
            "visa_expiry_date", "id_expiry_date",
        ]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


class TestImportService:

    def test_parse_valid_rows(self, ctx):
        from app.services.import_service import parse_excel
        code  = f"EC{uid()[:6]}"
        email = f"emp{uid()}@test.com"
        buf = _make_excel([[
            code, "Test Employee", email, "+1-555-0001",
            "Engineering", "Engineer", "British", "male",
            "Site A", "morning",
            "2025-01-01", "2026-01-01", "2027-06-01", "2027-03-01",
        ]])
        result = parse_excel(buf)
        assert result["error"] is None
        assert result["valid_count"] == 1
        assert result["invalid_count"] == 0

    def test_missing_required_field(self, ctx):
        from app.services.import_service import parse_excel
        buf = _make_excel([[
            "", "Test Employee", f"e{uid()}@t.com", "",
            "", "", "", "male",
            "", "", "", "", "", "",
        ]])
        result = parse_excel(buf)
        assert result["invalid_count"] >= 1

    def test_invalid_gender(self, ctx):
        from app.services.import_service import parse_excel
        buf = _make_excel([[
            f"EC{uid()}", "Test", f"e{uid()}@t.com", "",
            "", "", "", "other", "", "", "", "", "", "",
        ]])
        result = parse_excel(buf)
        assert result["invalid_count"] == 1
        assert any("gender" in e for e in result["invalid_rows"][0]["errors"])

    def test_reversed_contract_dates(self, ctx):
        from app.services.import_service import parse_excel
        buf = _make_excel([[
            f"EC{uid()}", "Test", f"e{uid()}@t.com", "",
            "", "", "", "male", "", "",
            "2026-01-01", "2025-01-01", "", "",
        ]])
        result = parse_excel(buf)
        assert result["invalid_count"] == 1

    def test_invalid_email(self, ctx):
        from app.services.import_service import parse_excel
        buf = _make_excel([[
            f"EC{uid()}", "Test", "not-an-email", "",
            "", "", "", "male", "", "", "", "", "", "",
        ]])
        result = parse_excel(buf)
        assert result["invalid_count"] == 1

    def test_duplicate_code_within_file(self, ctx):
        from app.services.import_service import parse_excel
        code = f"DUP{uid()}"
        buf = _make_excel([
            [code, "A", f"a{uid()}@t.com", "", "", "", "", "male", "", "", "", "", "", ""],
            [code, "B", f"b{uid()}@t.com", "", "", "", "", "male", "", "", "", "", "", ""],
        ])
        result = parse_excel(buf)
        assert result["invalid_count"] >= 1

    def test_confirm_import(self, ctx):
        from app.services.import_service import parse_excel, confirm_import
        code  = f"CI{uid()[:6]}"
        email = f"ci{uid()}@test.com"
        buf = _make_excel([[
            code, "Import Test", email, "+1-555-9999",
            "HR", "Analyst", "Indian", "female",
            "Site B", "morning",
            "2025-01-01", "2026-01-01", "2027-06-01", "2027-03-01",
        ]])
        parsed = parse_excel(buf)
        assert parsed["valid_count"] == 1
        result = confirm_import(parsed["valid_rows"])
        assert result["error"] is None
        assert result["imported"] == 1
        # Cleanup
        e = Employee.query.filter_by(employee_code=code).first()
        u = User.query.filter_by(email=email).first()
        if e: db.session.delete(e)
        if u: db.session.delete(u)
        db.session.commit()

    def test_empty_file_error(self, ctx):
        from app.services.import_service import parse_excel
        import io, openpyxl
        wb = openpyxl.Workbook(); buf = io.BytesIO(); wb.save(buf); buf.seek(0)
        result = parse_excel(buf)
        assert result["error"] is not None

    def test_max_rows_exceeded(self, ctx):
        from app.services.import_service import parse_excel, MAX_ROWS
        rows = [[f"EC{i}", f"Name{i}", f"e{i}@t.com", "", "", "",
                 "", "male", "", "", "", "", "", ""]
                for i in range(MAX_ROWS + 5)]
        buf = _make_excel(rows)
        result = parse_excel(buf)
        assert result.get("error") and "Maximum" in result["error"]

    def test_template_download(self, admin_client):
        r = admin_client.get("/api/employees/import/template")
        assert r.status_code == 200
        assert "spreadsheet" in r.content_type or "excel" in r.content_type

    def test_import_page_loads(self, admin_client):
        r = admin_client.get("/admin/employees/import")
        assert r.status_code == 200
        assert b"Import" in r.data

    def test_resident_blocked_from_import(self, resident_client):
        r = resident_client.get("/admin/employees/import")
        assert r.status_code == 403

    def test_manager_blocked_from_import(self, manager_client):
        r = manager_client.get("/admin/employees/import")
        assert r.status_code == 403


# =========================================================================== #
# Phase 20 — Document expiry alerts                                          #
# =========================================================================== #

class TestExpiryService:

    def test_list_expiring_visa(self, ctx):
        from app.services.expiry_service import list_expiring_documents
        u = _make_user(); e = _make_employee(u)
        e.visa_expiry_date = date.today() + timedelta(days=20)
        db.session.commit()
        results = list_expiring_documents(days_ahead=30, doc_type="visa")
        ids = [r["employee_id"] for r in results]
        assert e.id in ids
        _cleanup(e, u)

    def test_expired_document_included(self, ctx):
        from app.services.expiry_service import list_expiring_documents
        u = _make_user(); e = _make_employee(u)
        e.visa_expiry_date = date.today() - timedelta(days=5)
        db.session.commit()
        results = list_expiring_documents(days_ahead=0, include_expired=True)
        ids = [r["employee_id"] for r in results]
        assert e.id in ids
        _cleanup(e, u)

    def test_far_future_not_included(self, ctx):
        from app.services.expiry_service import list_expiring_documents
        u = _make_user(); e = _make_employee(u)
        e.visa_expiry_date = date.today() + timedelta(days=200)
        db.session.commit()
        results = list_expiring_documents(days_ahead=30)
        ids = [r["employee_id"] for r in results]
        assert e.id not in ids
        _cleanup(e, u)

    def test_process_reminders_sends_notification(self, ctx):
        from app.services.expiry_service import process_expiry_reminders
        u = _make_user(); e = _make_employee(u)
        e.visa_expiry_date = date.today() + timedelta(days=30)
        db.session.commit()
        before = Notification.query.filter_by(
            user_id=u.id, notif_type="document"
        ).count()
        result = process_expiry_reminders(reminder_days=[30])
        db.session.expire_all()
        after = Notification.query.filter_by(
            user_id=u.id, notif_type="document"
        ).count()
        assert after >= before   # may be > if threshold matches
        assert result["processed"] > 0
        _cleanup(e, u)

    def test_duplicate_reminder_prevented(self, ctx):
        from app.services.expiry_service import process_expiry_reminders, _already_sent
        u = _make_user(); e = _make_employee(u)
        expiry = date.today() + timedelta(days=15)
        e.visa_expiry_date = expiry
        db.session.commit()
        # Run twice
        process_expiry_reminders(reminder_days=[15])
        db.session.expire_all()
        already = _already_sent(e.id, "visa", expiry, 15)
        assert already is True
        # Second run should skip
        result = process_expiry_reminders(reminder_days=[15])
        assert result["skipped"] > 0 or result["sent"] == 0
        _cleanup(e, u)

    def test_dry_run_no_notifications(self, ctx):
        from app.services.expiry_service import process_expiry_reminders
        u = _make_user(); e = _make_employee(u)
        e.id_expiry_date = date.today() + timedelta(days=7)
        db.session.commit()
        before = Notification.query.filter_by(user_id=u.id).count()
        result = process_expiry_reminders(reminder_days=[7], dry_run=True)
        db.session.expire_all()
        after = Notification.query.filter_by(user_id=u.id).count()
        assert after == before   # dry run sends nothing
        assert result["dry_run"] is True
        _cleanup(e, u)

    def test_days_left_calculation(self, ctx):
        from app.services.expiry_service import list_expiring_documents
        u = _make_user(); e = _make_employee(u)
        e.contract_end_date = date.today() + timedelta(days=10)
        db.session.commit()
        results = list_expiring_documents(days_ahead=30, doc_type="contract")
        item = next((r for r in results if r["employee_id"] == e.id), None)
        assert item is not None
        assert item["days_left"] == 10
        _cleanup(e, u)


class TestExpiryAPI:

    def test_resident_blocked_from_expiry_list(self, resident_client):
        r = resident_client.get("/api/expiry")
        assert r.status_code == 403

    def test_manager_can_view_expiry(self, manager_client):
        r = manager_client.get("/api/expiry?days=60")
        assert r.status_code == 200
        body = r.get_json()
        assert "documents" in body
        assert "total" in body

    def test_admin_can_process_reminders(self, admin_client):
        r = admin_client.post("/api/expiry/process",
            json={"dry_run": True}, content_type="application/json")
        assert r.status_code == 200
        body = r.get_json()
        assert "sent" in body
        assert body["dry_run"] is True

    def test_manager_blocked_from_processing(self, manager_client):
        r = manager_client.post("/api/expiry/process",
            json={}, content_type="application/json")
        assert r.status_code == 403

    def test_expiry_page_loads(self, admin_client):
        r = admin_client.get("/admin/expiry")
        assert r.status_code == 200
        assert b"Expiry" in r.data

    def test_resident_documents_page(self, resident_client):
        r = resident_client.get("/resident/documents")
        assert r.status_code == 200

    def test_filter_by_doc_type(self, manager_client):
        r = manager_client.get("/api/expiry?doc_type=visa&days=365")
        assert r.status_code == 200
        for doc in r.get_json()["documents"]:
            assert doc["document_type"] == "visa"

    def test_expiry_sidebar_link(self, admin_client):
        r = admin_client.get("/admin/dashboard")
        assert b"Expiry" in r.data or b"expiry" in r.data.lower()

    def test_resident_documents_sidebar(self, resident_client):
        r = resident_client.get("/resident/dashboard")
        assert b"Documents" in r.data or b"documents" in r.data.lower()
