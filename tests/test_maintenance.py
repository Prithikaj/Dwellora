"""
dwellora — Phase 11 Maintenance Management tests.

Coverage:
  - Service: raise, assign, in-progress, resolve, close, reopen, priority
  - Resident room validation (own room only)
  - Status-transition guards
  - Technician CRUD
  - Overdue detection
  - AI classification (mocked — no real API key needed)
  - REST API: RBAC, happy paths, error responses
  - HTML pages
"""

import uuid
import pytest
from datetime import date, timedelta
from unittest.mock import patch

from app.extensions import db
from app.models.maintenance import (
    MaintenanceRequest, MaintenanceAssignment,
    MaintenanceHistory, Technician,
)
from app.models.building import Building, Floor, Room, Bed
from app.models.employee import Employee
from app.models.user import User
from app.models.allocation import Allocation
from app.services import maintenance_service as svc


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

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
    db.session.add(e); db.session.flush(); return e


def _make_building():
    b = Building(building_name=f"MB-{uid()}", gender_policy="mixed", is_active=True)
    db.session.add(b); db.session.flush(); return b


def _make_room(building=None):
    b = building or _make_building()
    f = Floor(building_id=b.id, floor_number=1); db.session.add(f); db.session.flush()
    r = Room(floor_id=f.id, room_number=f"R{uid()[:4]}", room_type="single",
             capacity=2, gender_eligibility="mixed", monthly_rent=0, status="active")
    db.session.add(r); db.session.commit(); return b, r


def _make_tech(speciality="electrical"):
    t = Technician(full_name=f"Tech {uid()}", speciality=speciality, is_active=True)
    db.session.add(t); db.session.commit(); return t


def _allocate(employee_id, room):
    bed = Bed(room_id=room.id, bed_number=f"B{uid()[:4]}", status="available")
    db.session.add(bed); db.session.flush()
    a = Allocation(employee_id=employee_id, bed_id=bed.id,
                   check_in_date=date.today(), status="checked_in")
    db.session.add(a); db.session.commit(); return bed, a


def _cleanup(*objs):
    for o in objs:
        try: db.session.delete(o)
        except Exception: pass
    try: db.session.commit()
    except Exception: db.session.rollback()


# =========================================================================== #
# TestMaintenanceServiceLifecycle                                             #
# =========================================================================== #

class TestMaintenanceServiceLifecycle:

    def test_raise_request_manager(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        req = svc.raise_request(e.id, r.id, "electrical",
                                "Light bulb has stopped working in room", "low",
                                actor_role="manager")
        assert req["status"] == "open"
        assert req["category"] == "electrical"
        _cleanup(db.session.get(MaintenanceRequest, req["id"]), e, u, b)

    def test_raise_requires_allocated_room_for_resident(self, ctx):
        b, r = _make_room()
        u = _make_user(); e = _make_employee(u)
        # Employee has no allocation → should fail for resident role
        with pytest.raises(ValueError, match="allocated room"):
            svc.raise_request(e.id, r.id, "electrical",
                              "Some issue with the electrics", "medium",
                              actor_role="resident")
        _cleanup(e, u, b)

    def test_raise_allowed_when_resident_allocated(self, ctx):
        b, r = _make_room()
        u = _make_user(); e = _make_employee(u)
        bed, alloc = _allocate(e.id, r)
        req = svc.raise_request(e.id, r.id, "plumbing",
                                "Water tap dripping constantly in room", "medium",
                                actor_role="resident")
        assert req["status"] == "open"
        _cleanup(db.session.get(MaintenanceRequest, req["id"]), alloc, e, u, b)

    def test_invalid_category_raises(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        with pytest.raises(ValueError, match="category"):
            svc.raise_request(e.id, r.id, "magic", "Some description here", "low",
                              actor_role="manager")
        _cleanup(e, u, b)

    def test_short_description_raises(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        with pytest.raises(ValueError, match="10 characters"):
            svc.raise_request(e.id, r.id, "other", "short", "low", actor_role="manager")
        _cleanup(e, u, b)

    def test_assign_technician(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        t = _make_tech()
        req_d = svc.raise_request(e.id, r.id, "electrical",
                                  "Light fixture is broken and flickering", "medium",
                                  actor_role="manager")
        result = svc.assign_technician(req_d["id"], t.id, u.id)
        assert result["status"] == "assigned"
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), t, e, u, b)

    def test_assign_to_resolved_raises(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        t = _make_tech()
        req_d = svc.raise_request(e.id, r.id, "plumbing",
                                  "Pipe is leaking under the sink badly", "high",
                                  actor_role="manager")
        svc.assign_technician(req_d["id"], t.id, u.id)
        svc.mark_in_progress(req_d["id"], u.id)
        svc.mark_resolved(req_d["id"], u.id)
        with pytest.raises(ValueError, match="resolved"):
            svc.assign_technician(req_d["id"], t.id, u.id)
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), t, e, u, b)

    def test_in_progress_then_resolve(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        t = _make_tech()
        req_d = svc.raise_request(e.id, r.id, "hvac",
                                  "Air conditioning not cooling the room at all", "high",
                                  actor_role="manager")
        svc.assign_technician(req_d["id"], t.id, u.id)
        svc.mark_in_progress(req_d["id"], u.id)
        result = svc.mark_resolved(req_d["id"], u.id, "Fixed the AC unit")
        assert result["status"] == "resolved"
        assert result["resolved_at"] is not None
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), t, e, u, b)

    def test_close_request(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        t = _make_tech()
        req_d = svc.raise_request(e.id, r.id, "furniture",
                                  "Chair is broken and unusable in the room", "low",
                                  actor_role="manager")
        svc.assign_technician(req_d["id"], t.id, u.id)
        svc.mark_in_progress(req_d["id"], u.id)
        svc.mark_resolved(req_d["id"], u.id)
        result = svc.close_request(req_d["id"], u.id)
        assert result["status"] == "closed"
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), t, e, u, b)

    def test_reopen_request(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        t = _make_tech()
        req_d = svc.raise_request(e.id, r.id, "cleaning",
                                  "Common area floor needs deep cleaning urgently", "medium",
                                  actor_role="manager")
        svc.assign_technician(req_d["id"], t.id, u.id)
        svc.mark_in_progress(req_d["id"], u.id)
        svc.mark_resolved(req_d["id"], u.id)
        result = svc.reopen_request(req_d["id"], u.id, "Issue recurred")
        assert result["status"] == "reopened"
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), t, e, u, b)

    def test_cannot_close_open_request(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        req_d = svc.raise_request(e.id, r.id, "other",
                                  "General cleaning required in this area", "low",
                                  actor_role="manager")
        with pytest.raises(ValueError, match="resolved"):
            svc.close_request(req_d["id"], u.id)
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), e, u, b)

    def test_history_written(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        t = _make_tech()
        req_d = svc.raise_request(e.id, r.id, "electrical",
                                  "Socket is sparking and not working", "urgent",
                                  actor_role="manager")
        svc.assign_technician(req_d["id"], t.id, u.id)
        history = svc.get_history(req_d["id"])
        assert len(history) >= 2
        statuses = [h["new_status"] for h in history]
        assert "open" in statuses
        assert "assigned" in statuses
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), t, e, u, b)

    def test_update_priority(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        req_d = svc.raise_request(e.id, r.id, "plumbing",
                                  "Water pressure is very low in the bathroom", "low",
                                  actor_role="manager")
        result = svc.update_priority(req_d["id"], "urgent", u.id)
        assert result["priority"] == "urgent"
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), e, u, b)

    def test_list_requests_filter(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        req_d = svc.raise_request(e.id, r.id, "electrical",
                                  "Main light switch is broken completely", "medium",
                                  actor_role="manager")
        items, meta = svc.list_requests(employee_id=e.id, category="electrical")
        ids = [x["id"] for x in items]
        assert req_d["id"] in ids
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), e, u, b)

    def test_overdue_requests(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        req_d = svc.raise_request(e.id, r.id, "structural",
                                  "Wall crack near the window is widening", "high",
                                  actor_role="manager")
        # Backdate created_at
        req_obj = db.session.get(MaintenanceRequest, req_d["id"])
        from datetime import timezone
        req_obj.created_at = __import__('datetime').datetime.now(timezone.utc) - \
                              __import__('datetime').timedelta(days=5)
        db.session.commit()
        overdue = svc.overdue_requests(days_open=3)
        ids = [x["id"] for x in overdue]
        assert req_d["id"] in ids
        _cleanup(req_obj, e, u, b)


# =========================================================================== #
# TestTechnicianService                                                       #
# =========================================================================== #

class TestTechnicianService:

    def test_create_technician(self, ctx):
        t = svc.create_technician({"full_name": f"Tech {uid()}", "speciality": "hvac"})
        assert t["full_name"] is not None
        _cleanup(db.session.get(Technician, t["id"]))

    def test_duplicate_email_raises(self, ctx):
        email = f"tech{uid()}@t.com"
        t1 = svc.create_technician({"full_name": "T1", "email": email})
        with pytest.raises(ValueError, match="already exists"):
            svc.create_technician({"full_name": "T2", "email": email})
        _cleanup(db.session.get(Technician, t1["id"]))

    def test_list_active_technicians(self, ctx):
        t = _make_tech()
        result = svc.list_technicians(active_only=True)
        ids = [x["id"] for x in result]
        assert t.id in ids
        _cleanup(t)

    def test_update_technician(self, ctx):
        t = _make_tech()
        result = svc.update_technician(t.id, {"speciality": "plumbing"})
        assert result["speciality"] == "plumbing"
        _cleanup(t)

    def test_recommend_technician(self, ctx):
        t = _make_tech("electrical")
        result = svc.recommend_technician("electrical")
        assert result is not None
        # The recommendation returns the least-loaded technician with matching speciality
        assert result["speciality"] is not None
        assert "electrical" in (result["speciality"] or "").lower()
        _cleanup(t)

    def test_inactive_technician_not_assigned(self, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        t = _make_tech(); t.is_active = False; db.session.commit()
        req_d = svc.raise_request(e.id, r.id, "electrical",
                                  "Fan stopped working completely", "low",
                                  actor_role="manager")
        with pytest.raises(ValueError, match="not active"):
            svc.assign_technician(req_d["id"], t.id, u.id)
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), t, e, u, b)


# =========================================================================== #
# TestAIClassification                                                        #
# =========================================================================== #

class TestAIClassification:

    def test_classify_no_api_key(self, ctx):
        with patch.dict("os.environ", {"GROQ_API_KEY": ""}):
            result = svc.classify_complaint("The tap is dripping badly in my room")
        assert result["ai_used"] is False
        assert result["category"] in ("other", "plumbing", "electrical", "hvac",
                                      "furniture", "appliance", "cleaning", "structural")

    def test_classify_short_description(self, ctx):
        # Short description — should still return a valid dict
        result = svc.classify_complaint("x" * 5)
        assert "category" in result
        assert "priority" in result


# =========================================================================== #
# TestMaintenanceAPI                                                          #
# =========================================================================== #

class TestMaintenanceAPIAccess:

    def test_unauthenticated_blocked(self, client):
        r = client.get("/api/maintenance")
        assert r.status_code in (302, 401)

    def test_resident_can_list_own(self, resident_client):
        r = resident_client.get("/api/maintenance")
        assert r.status_code == 200

    def test_manager_can_list_all(self, manager_client):
        r = manager_client.get("/api/maintenance")
        assert r.status_code == 200

    def test_resident_blocked_from_technicians(self, resident_client):
        r = resident_client.get("/api/technicians")
        assert r.status_code == 403

    def test_manager_can_list_technicians(self, manager_client):
        r = manager_client.get("/api/technicians")
        assert r.status_code == 200

    def test_manager_cannot_create_technician(self, manager_client):
        r = manager_client.post("/api/technicians",
            json={"full_name": "New Tech"}, content_type="application/json")
        assert r.status_code == 403

    def test_admin_can_create_technician(self, admin_client, ctx):
        r = admin_client.post("/api/technicians",
            json={"full_name": f"AdminTech {uid()}", "speciality": "electrical"},
            content_type="application/json")
        assert r.status_code == 201
        tid = r.get_json()["id"]
        with admin_client.application.app_context():
            t = db.session.get(Technician, tid)
            if t: db.session.delete(t); db.session.commit()


class TestMaintenanceAPICRUD:

    def test_raise_request_as_manager(self, manager_client, ctx):
        b, r = _make_room()
        u = _make_user(); e = _make_employee(u)
        resp = manager_client.post("/api/maintenance",
            json={"employee_id": e.id, "room_id": r.id,
                  "category": "electrical", "priority": "low",
                  "description": "Light bulb is not working in the room"},
            content_type="application/json")
        assert resp.status_code == 201
        req_id = resp.get_json()["id"]
        with manager_client.application.app_context():
            req = db.session.get(MaintenanceRequest, req_id)
            if req: db.session.delete(req)
            db.session.commit()
        _cleanup(e, u, b)

    def test_assign_endpoint(self, manager_client, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        t = _make_tech()
        req_d = svc.raise_request(e.id, r.id, "plumbing",
                                  "Toilet flush broken and not working", "medium",
                                  actor_role="manager")
        resp = manager_client.post(f"/api/maintenance/{req_d['id']}/assign",
            json={"technician_id": t.id}, content_type="application/json")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "assigned"
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), t, e, u, b)

    def test_resolve_endpoint(self, manager_client, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        t = _make_tech()
        req_d = svc.raise_request(e.id, r.id, "appliance",
                                  "Water heater not working at all in the room", "high",
                                  actor_role="manager")
        svc.assign_technician(req_d["id"], t.id, u.id)
        svc.mark_in_progress(req_d["id"], u.id)
        resp = manager_client.post(f"/api/maintenance/{req_d['id']}/resolve",
            json={"notes": "Replaced heating element"}, content_type="application/json")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "resolved"
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), t, e, u, b)

    def test_404_on_missing(self, manager_client):
        r = manager_client.get("/api/maintenance/99999999")
        assert r.status_code == 404

    def test_history_endpoint(self, manager_client, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        req_d = svc.raise_request(e.id, r.id, "cleaning",
                                  "Room has not been cleaned for several days", "low",
                                  actor_role="manager")
        resp = manager_client.get(f"/api/maintenance/{req_d['id']}/history")
        assert resp.status_code == 200
        assert "history" in resp.get_json()
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), e, u, b)

    def test_overdue_endpoint(self, manager_client):
        r = manager_client.get("/api/maintenance/overdue?days=3")
        assert r.status_code == 200
        assert "requests" in r.get_json()

    def test_resident_cannot_view_other_request(self, resident_client, ctx):
        b, r = _make_room()
        u = _make_user("manager"); e = _make_employee(u)
        req_d = svc.raise_request(e.id, r.id, "other",
                                  "General issue with the room facilities", "low",
                                  actor_role="manager")
        resp = resident_client.get(f"/api/maintenance/{req_d['id']}")
        assert resp.status_code == 403
        _cleanup(db.session.get(MaintenanceRequest, req_d["id"]), e, u, b)

    def test_classify_endpoint(self, resident_client):
        r = resident_client.post("/api/maintenance/classify",
            json={"description": "The water tap in my bathroom is dripping loudly"},
            content_type="application/json")
        assert r.status_code == 200
        body = r.get_json()
        assert "category" in body
        assert "priority" in body


class TestMaintenanceHTMLPages:

    def test_manager_list_loads(self, manager_client):
        r = manager_client.get("/maintenance")
        assert r.status_code == 200
        assert b"Maintenance" in r.data

    def test_manager_detail_404(self, manager_client):
        r = manager_client.get("/maintenance/99999999")
        assert r.status_code == 404

    def test_resident_maintenance_list(self, resident_client):
        r = resident_client.get("/resident/maintenance")
        assert r.status_code == 200

    def test_resident_raise_form(self, resident_client):
        r = resident_client.get("/resident/maintenance/new")
        assert r.status_code == 200
        assert b"Raise" in r.data

    def test_manager_sidebar_has_maintenance(self, manager_client):
        r = manager_client.get("/manager/dashboard")
        assert b"Maintenance" in r.data

    def test_resident_sidebar_has_maintenance(self, resident_client):
        r = resident_client.get("/resident/dashboard")
        assert b"Maintenance" in r.data


class TestTechnicianDirectoryAndRBAC:

    @staticmethod
    def _login_client(app, email, password):
        from flask import g as _flask_g
        _flask_g.pop("_login_user", None)
        c = app.test_client()
        c.post("/auth/login", data={"email": email, "password": password}, follow_redirects=False)
        _flask_g.pop("_login_user", None)
        return c

    def test_admin_manages_technician_directory_manager_read_only(self, app, ctx):
        from flask import g as _flask_g

        c_admin = self._login_client(app, "admin@dwellora.local", "Admin@1234!")
        c_mgr   = self._login_client(app, "manager@dwellora.local", "Manager@1234!")
        c_res   = self._login_client(app, "carlos.reyes@dwellora.local", "Resident@1234!")

        _flask_g.pop("_login_user", None)
        assert c_admin.get("/admin/technicians").status_code == 200
        _flask_g.pop("_login_user", None)
        assert c_mgr.get("/admin/technicians").status_code == 403
        _flask_g.pop("_login_user", None)
        assert c_res.get("/admin/technicians").status_code == 403
        _flask_g.pop("_login_user", None)
        assert c_mgr.get("/technicians").status_code == 200
        _flask_g.pop("_login_user", None)
        assert c_res.get("/technicians").status_code == 403

        # Admin creates technician with assigned_buildings & availability_status
        _flask_g.pop("_login_user", None)
        r_create = c_admin.post(
            "/api/technicians",
            json={
                "full_name": f"Ravi Kumar {uid()}",
                "phone": "+971-55-7770001",
                "email": f"ravi_{uid()}@t.com",
                "speciality": "Plumbing",
                "assigned_buildings": "Building A, Building B",
                "availability_status": "available",
            },
            content_type="application/json",
        )
        assert r_create.status_code == 201
        tech = r_create.get_json()
        assert tech["assigned_buildings"] == "Building A, Building B"
        assert tech["effective_status"] == "available"

        # Manager cannot update technician record (403); Admin can (200)
        _flask_g.pop("_login_user", None)
        assert c_mgr.patch(
            f"/api/technicians/{tech['id']}",
            json={"availability_status": "busy"},
            content_type="application/json",
        ).status_code == 403

        _flask_g.pop("_login_user", None)
        r_patch = c_admin.patch(
            f"/api/technicians/{tech['id']}",
            json={"availability_status": "busy"},
            content_type="application/json",
        )
        assert r_patch.status_code == 200
        assert r_patch.get_json()["effective_status"] == "busy"

        t_db = db.session.get(Technician, tech["id"])
        _cleanup(t_db)

    def test_resident_blocked_from_workflow_mutations_and_reassignment_closure(self, app, ctx):
        from flask import g as _flask_g
        from app.models.building import ManagerBuilding
        from app.models.maintenance import MaintenanceAssignment
        from app.models.notification import Notification

        _flask_g.pop("_login_user", None)
        b_ok, r_ok = _make_room()
        b_other, r_other = _make_room()
        u_res = _make_user("resident"); e_res = _make_employee(u_res)
        u_mgr = _make_user("manager")
        db.session.add(ManagerBuilding(user_id=u_mgr.id, building_id=b_ok.id))
        t1 = _make_tech()
        t2 = _make_tech()
        db.session.commit()

        req_ok = svc.raise_request(
            e_res.id, r_ok.id, "plumbing",
            "Bathroom pipe leaking steadily under sink", "high",
            actor_role="manager",
        )
        req_other = svc.raise_request(
            e_res.id, r_other.id, "electrical",
            "Ceiling light flickering in hallway area", "medium",
            actor_role="manager",
        )

        # Resident cannot call /in-progress or /resolve
        c_res = self._login_client(app, u_res.email, "Test@12345!")
        assert c_res.post(f"/api/maintenance/{req_ok['id']}/in-progress", json={}).status_code == 403
        _flask_g.pop("_login_user", None)
        assert c_res.post(f"/api/maintenance/{req_ok['id']}/resolve", json={}).status_code == 403

        # Scoped manager blocked on unassigned building, allowed on assigned building
        c_mgr = self._login_client(app, u_mgr.email, "Test@12345!")
        assert c_mgr.get(f"/api/maintenance/{req_other['id']}").status_code == 403
        _flask_g.pop("_login_user", None)
        assert c_mgr.post(
            f"/api/maintenance/{req_other['id']}/assign",
            json={"technician_id": t1.id},
        ).status_code == 403

        # Assign t1 then reassign t2 -> old assignment marked reassigned
        _flask_g.pop("_login_user", None)
        r_a1 = c_mgr.post(f"/api/maintenance/{req_ok['id']}/assign", json={"technician_id": t1.id})
        assert r_a1.status_code == 200
        assert "dispatch_notice" in r_a1.get_json()

        _flask_g.pop("_login_user", None)
        r_a2 = c_mgr.post(f"/api/maintenance/{req_ok['id']}/assign", json={"technician_id": t2.id})
        assert r_a2.status_code == 200
        assigns = MaintenanceAssignment.query.filter_by(request_id=req_ok["id"]).order_by(MaintenanceAssignment.id).all()
        assert len(assigns) == 2
        assert assigns[0].status == "reassigned"
        assert assigns[1].status == "assigned"

        # Resolve -> Close verifies and notifies resident
        _flask_g.pop("_login_user", None)
        assert c_mgr.post(f"/api/maintenance/{req_ok['id']}/resolve", json={"notes": "Pipe fixed"}).status_code == 200
        _flask_g.pop("_login_user", None)
        assert c_mgr.post(f"/api/maintenance/{req_ok['id']}/close", json={"notes": "Verified"}).status_code == 200

        closed_notif = Notification.query.filter_by(
            user_id=u_res.id, title="Maintenance Request Verified & Closed"
        ).first()
        assert closed_notif is not None

        # Admin maintenance portal renders with adminSidebar
        c_admin = self._login_client(app, "admin@dwellora.local", "Admin@1234!")
        r_adm = c_admin.get("/admin/maintenance")
        assert r_adm.status_code == 200
        assert b"adminSidebar" in r_adm.data

        ManagerBuilding.query.filter_by(user_id=u_mgr.id).delete()
        Notification.query.filter_by(user_id=u_res.id).delete()
        Notification.query.filter_by(user_id=u_mgr.id).delete()
        db.session.commit()
        _cleanup(
            db.session.get(MaintenanceRequest, req_ok["id"]),
            db.session.get(MaintenanceRequest, req_other["id"]),
            t1, t2, e_res, u_res, u_mgr, b_ok, b_other,
        )

    def test_duplicate_active_maintenance_request_blocked_until_closed(self, app, ctx):
        from flask import g as _flask_g

        b, r = _make_room()
        u_res = _make_user("resident")
        e_res = _make_employee(u_res)
        bed, alloc = _allocate(e_res.id, r)
        t = _make_tech("plumbing")
        u_mgr = _make_user("manager")
        db.session.commit()

        c_res = self._login_client(app, u_res.email, "Test@12345!")

        # 1st submission succeeds (open / unassigned)
        r1 = c_res.post(
            "/api/maintenance",
            json={
                "room_id": r.id,
                "category": "plumbing",
                "priority": "high",
                "description": "Bathroom sink tap is leaking continuously",
            },
            content_type="application/json",
        )
        assert r1.status_code == 201
        req1_id = r1.get_json()["id"]

        # 2nd submission for the same issue while still open/unassigned -> blocked (409), only 1 exists
        _flask_g.pop("_login_user", None)
        r2 = c_res.post(
            "/api/maintenance",
            json={
                "room_id": r.id,
                "category": "plumbing",
                "priority": "urgent",
                "description": "Tap still leaking and not yet assigned",
            },
            content_type="application/json",
        )
        assert r2.status_code == 409
        assert "already exists" in r2.get_json()["error"]
        assert MaintenanceRequest.query.filter_by(room_id=r.id, category="plumbing").count() == 1

        # Once resolved and closed, a new issue in the same category can be raised again
        svc.assign_technician(req1_id, t.id, u_mgr.id)
        svc.mark_resolved(req1_id, u_mgr.id, "Fixed")
        svc.close_request(req1_id, u_mgr.id, "Verified")

        _flask_g.pop("_login_user", None)
        r3 = c_res.post(
            "/api/maintenance",
            json={
                "room_id": r.id,
                "category": "plumbing",
                "priority": "medium",
                "description": "Shower head started dripping this week",
            },
            content_type="application/json",
        )
        assert r3.status_code == 201
        req3_id = r3.get_json()["id"]

        _cleanup(
            db.session.get(MaintenanceRequest, req1_id),
            db.session.get(MaintenanceRequest, req3_id),
            alloc, t, e_res, u_res, u_mgr, b,
        )

    def test_technician_active_work_decreases_when_resolved(self, ctx):
        b1, r1 = _make_room()
        b2, r2 = _make_room()
        u_mgr = _make_user("manager"); e_mgr = _make_employee(u_mgr)
        t = _make_tech("electrical")
        db.session.commit()

        assert svc.get_technician(t.id)["active_jobs"] == 0

        req1 = svc.raise_request(
            e_mgr.id, r1.id, "electrical",
            "Ceiling light broken in first room", "medium", actor_role="manager",
        )
        req2 = svc.raise_request(
            e_mgr.id, r2.id, "electrical",
            "Power socket loose in second room", "high", actor_role="manager",
        )
        svc.assign_technician(req1["id"], t.id, u_mgr.id)
        svc.assign_technician(req2["id"], t.id, u_mgr.id)
        t_busy = svc.get_technician(t.id)
        assert t_busy["active_jobs"] == 2
        assert t_busy["effective_status"] == "busy"

        # Solve 1st issue -> active_jobs decreases from 2 to 1
        svc.mark_in_progress(req1["id"], u_mgr.id)
        svc.mark_resolved(req1["id"], u_mgr.id, "Replaced bulb")
        t_one = svc.get_technician(t.id)
        assert t_one["active_jobs"] == 1
        assert t_one["effective_status"] == "busy"

        # Solve 2nd issue -> active_jobs decreases from 1 to 0, back to available
        svc.mark_resolved(req2["id"], u_mgr.id, "Fixed socket")
        t_done = svc.get_technician(t.id)
        assert t_done["active_jobs"] == 0
        assert t_done["effective_status"] == "available"

        _cleanup(
            db.session.get(MaintenanceRequest, req1["id"]),
            db.session.get(MaintenanceRequest, req2["id"]),
            t, e_mgr, u_mgr, b1, b2,
        )
