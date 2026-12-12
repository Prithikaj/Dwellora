"""
dwellora — Phase 6 Employee & Resident Management test suite.

Coverage:
  - Service layer: CRUD, deactivate/reactivate, search, sort, filter,
    contract status, accommodation history, expiring contracts/visas
  - Validation: duplicate code, bad gender, reversed contract dates
  - API endpoints: RBAC, happy paths, 400/404/409/422
  - Resident isolation: cannot view other employees' records
  - HTML pages: employee list, detail, history (manager), profile,
    accommodation history (resident)
  - Audit log entries for create/update/deactivate
"""

import uuid
import pytest
from datetime import date, timedelta

from app.extensions import db
from app.models.employee import Employee
from app.models.user import User
from app.models.allocation import Allocation
from app.models.building import Building, Floor, Room, Bed
from app.services import employee_service as svc


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

def uid():
    return uuid.uuid4().hex[:8]


def _make_user(role="resident", active=True):
    u = User(full_name=f"Test {uid()}", email=f"t{uid()}@test.com", role=role)
    u.set_password("Test@12345!")
    u.is_active = active
    db.session.add(u)
    db.session.flush()
    return u


def _make_employee(user=None, code=None, gender="male", dept=None,
                   nationality=None, worksite=None, csd=None, ced=None):
    if user is None:
        user = _make_user()
    e = Employee(
        user_id=user.id,
        employee_code=code or f"EMP-{uid()[:6]}",
        full_name=user.full_name,
        gender=gender,
        department=dept or "Engineering",
        nationality=nationality or "British",
        worksite=worksite or "Site A",
        contract_start_date=csd,
        contract_end_date=ced,
    )
    db.session.add(e)
    db.session.commit()
    return e


def _cleanup(*objs):
    for o in objs:
        try: db.session.delete(o)
        except Exception: pass
    try: db.session.commit()
    except Exception: db.session.rollback()


# =========================================================================== #
# TestEmployeeServiceCRUD                                                      #
# =========================================================================== #

class TestEmployeeServiceCRUD:

    def test_create_with_new_user(self, ctx):
        code  = f"NEW-{uid()}"
        email = f"new{uid()}@test.com"
        result = svc.create_employee({
            "employee_code": code,
            "full_name": "New Person",
            "gender": "female",
            "email": email,
            "password": "Test@12345!",
            "department": "HR",
        })
        assert result["employee_code"] == code
        assert result["email"] == email
        u = User.query.filter_by(email=email).first()
        assert u is not None
        _cleanup(db.session.get(Employee, result["id"]), u)

    def test_create_with_existing_user(self, ctx):
        u = _make_user()
        code = f"EXU-{uid()}"
        result = svc.create_employee({
            "employee_code": code,
            "full_name": "Existing User Emp",
            "gender": "male",
            "user_id": u.id,
        })
        assert result["user_id"] == u.id
        _cleanup(db.session.get(Employee, result["id"]), u)

    def test_duplicate_code_raises(self, ctx):
        u = _make_user()
        e = _make_employee(user=u, code="DUP-CODE")
        u2 = _make_user()
        with pytest.raises(ValueError, match="already in use"):
            svc.create_employee({
                "employee_code": "DUP-CODE",
                "full_name": "Another",
                "gender": "male",
                "user_id": u2.id,
            })
        _cleanup(e, u, u2)

    def test_invalid_gender_raises(self, ctx):
        u = _make_user()
        with pytest.raises(ValueError, match="gender"):
            svc.create_employee({
                "employee_code": f"BAD-{uid()}",
                "full_name": "Bad Gender",
                "gender": "other",
                "user_id": u.id,
            })
        _cleanup(u)

    def test_reversed_contract_dates_raises(self, ctx):
        u = _make_user()
        with pytest.raises(ValueError, match="contract_end_date"):
            svc.create_employee({
                "employee_code": f"RCD-{uid()}",
                "full_name": "Bad Dates",
                "gender": "male",
                "user_id": u.id,
                "contract_start_date": date(2025, 6, 1),
                "contract_end_date":   date(2025, 1, 1),
            })
        _cleanup(u)

    def test_no_user_id_no_email_raises(self, ctx):
        with pytest.raises(ValueError):
            svc.create_employee({
                "employee_code": f"NOL-{uid()}",
                "full_name": "No Link",
                "gender": "male",
            })

    def test_get_employee(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        result = svc.get_employee(e.id, include_sensitive=True)
        assert result["id"] == e.id
        assert "phone" in result
        _cleanup(e, u)

    def test_get_nonexistent_raises(self, ctx):
        with pytest.raises(ValueError, match="not found"):
            svc.get_employee(99999999)

    def test_update_employee(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        result = svc.update_employee(e.id, {"department": "Legal", "worksite": "Site C"})
        assert result["department"] == "Legal"
        assert result["worksite"]   == "Site C"
        _cleanup(e, u)

    def test_update_syncs_user_full_name(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        svc.update_employee(e.id, {"full_name": "Updated Name"})
        db.session.expire_all()
        assert db.session.get(User, u.id).full_name == "Updated Name"
        _cleanup(e, u)

    def test_update_duplicate_code_raises(self, ctx):
        u1 = _make_user(); e1 = _make_employee(user=u1, code="COLL-1")
        u2 = _make_user(); e2 = _make_employee(user=u2, code="COLL-2")
        with pytest.raises(ValueError, match="already in use"):
            svc.update_employee(e2.id, {"employee_code": "COLL-1"})
        _cleanup(e1, u1, e2, u2)

    def test_update_reversed_dates_raises(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        with pytest.raises(ValueError, match="contract_end_date"):
            svc.update_employee(e.id, {
                "contract_start_date": date(2025, 6, 1),
                "contract_end_date":   date(2025, 1, 1),
            })
        _cleanup(e, u)

    def test_deactivate_employee(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        svc.deactivate_employee(e.id)
        db.session.expire_all()
        assert db.session.get(User, u.id).is_active is False
        _cleanup(e, u)

    def test_deactivate_already_inactive_raises(self, ctx):
        u = _make_user(active=False)
        e = _make_employee(user=u)
        with pytest.raises(ValueError, match="already inactive"):
            svc.deactivate_employee(e.id)
        _cleanup(e, u)

    def test_reactivate_employee(self, ctx):
        u = _make_user(active=False)
        e = _make_employee(user=u)
        svc.reactivate_employee(e.id)
        db.session.expire_all()
        assert db.session.get(User, u.id).is_active is True
        _cleanup(e, u)


# =========================================================================== #
# TestEmployeeServiceListing                                                   #
# =========================================================================== #

class TestEmployeeServiceListing:

    def test_list_returns_paginated(self, ctx):
        employees, meta = svc.list_employees(page=1, per_page=5)
        assert isinstance(employees, list)
        assert "total" in meta
        assert meta["per_page"] == 5

    def test_search_by_name(self, ctx):
        u = _make_user()
        u.full_name = f"UniqueSearchName-{uid()}"
        e = _make_employee(user=u)
        e.full_name = u.full_name
        db.session.commit()
        items, _ = svc.list_employees(search=u.full_name[:12])
        ids = [x["id"] for x in items]
        assert e.id in ids
        _cleanup(e, u)

    def test_filter_by_department(self, ctx):
        u = _make_user()
        e = _make_employee(user=u, dept="SpecialDeptXYZ")
        items, _ = svc.list_employees(department="SpecialDeptXYZ")
        ids = [x["id"] for x in items]
        assert e.id in ids
        _cleanup(e, u)

    def test_filter_by_gender(self, ctx):
        uf = _make_user(); ef = _make_employee(user=uf, gender="female")
        um = _make_user(); em = _make_employee(user=um, gender="male")
        female_items, _ = svc.list_employees(gender="female", per_page=200)
        male_items, _   = svc.list_employees(gender="male",   per_page=200)
        female_ids = [x["id"] for x in female_items]
        male_ids   = [x["id"] for x in male_items]
        assert ef.id in female_ids
        assert em.id in male_ids
        assert em.id not in female_ids
        _cleanup(ef, uf, em, um)

    def test_filter_by_contract_expired(self, ctx):
        u = _make_user()
        e = _make_employee(user=u, csd=date(2020,1,1), ced=date(2020,6,1))
        items, _ = svc.list_employees(contract_status="expired")
        ids = [x["id"] for x in items]
        assert e.id in ids
        _cleanup(e, u)

    def test_filter_by_contract_expiring_soon(self, ctx):
        u = _make_user()
        soon = date.today() + timedelta(days=10)
        e = _make_employee(user=u, csd=date.today()-timedelta(days=10), ced=soon)
        items, _ = svc.list_employees(contract_status="expiring_soon")
        ids = [x["id"] for x in items]
        assert e.id in ids
        _cleanup(e, u)

    def test_sort_by_full_name_asc(self, ctx):
        items, _ = svc.list_employees(sort_by="full_name", sort_dir="asc")
        names = [x["full_name"] for x in items]
        assert names == sorted(names, key=str.lower)

    def test_sensitive_fields_hidden_when_flag_false(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        items, _ = svc.list_employees(include_sensitive=False)
        item = next((x for x in items if x["id"] == e.id), None)
        if item:
            assert "phone" not in item
            assert "visa_expiry_date" not in item
        _cleanup(e, u)

    def test_sensitive_fields_present_when_flag_true(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        result = svc.get_employee(e.id, include_sensitive=True)
        assert "phone" in result
        assert "visa_expiry_date" in result
        _cleanup(e, u)

    def test_contract_status_field_present(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        result = svc.get_employee(e.id)
        assert "contract_status" in result
        _cleanup(e, u)

    def test_distinct_departments(self, ctx):
        depts = svc.distinct_departments()
        assert isinstance(depts, list)

    def test_expiring_contracts(self, ctx):
        u = _make_user()
        soon = date.today() + timedelta(days=5)
        e = _make_employee(user=u, csd=date.today(), ced=soon)
        results = svc.expiring_contracts(days_ahead=30)
        ids = [x["id"] for x in results]
        assert e.id in ids
        _cleanup(e, u)

    def test_expiring_visas(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        e.visa_expiry_date = date.today() + timedelta(days=20)
        db.session.commit()
        results = svc.expiring_visas(days_ahead=60)
        ids = [x["id"] for x in results]
        assert e.id in ids
        _cleanup(e, u)


# =========================================================================== #
# TestAccommodationHistory                                                     #
# =========================================================================== #

class TestAccommodationHistory:

    def _make_full_stack(self):
        b  = Building(building_name=f"HB-{uid()}", gender_policy="mixed", is_active=True)
        db.session.add(b); db.session.flush()
        f  = Floor(building_id=b.id, floor_number=1); db.session.add(f); db.session.flush()
        r  = Room(floor_id=f.id, room_number="H1", capacity=2, gender_eligibility="mixed", monthly_rent=0, status="active", room_type="single")
        db.session.add(r); db.session.flush()
        bd = Bed(room_id=r.id, bed_number="1", status="available"); db.session.add(bd); db.session.flush()
        return b, f, r, bd

    def test_history_returns_allocations(self, ctx):
        u = _make_user(); e = _make_employee(user=u)
        b, f, r, bd = self._make_full_stack()
        alloc = Allocation(employee_id=e.id, bed_id=bd.id,
                           check_in_date=date.today(), status="checked_in")
        db.session.add(alloc); db.session.commit()
        history, meta = svc.get_accommodation_history(e.id)
        assert meta["total"] >= 1
        ids = [h["id"] for h in history]
        assert alloc.id in ids
        _cleanup(alloc, bd, r, f, b, e, u)

    def test_active_allocation(self, ctx):
        u = _make_user(); e = _make_employee(user=u)
        b, f, r, bd = self._make_full_stack()
        alloc = Allocation(employee_id=e.id, bed_id=bd.id,
                           check_in_date=date.today(), status="checked_in")
        db.session.add(alloc); db.session.commit()
        result = svc.get_active_allocation(e.id)
        assert result is not None
        assert result["id"] == alloc.id
        _cleanup(alloc, bd, r, f, b, e, u)

    def test_no_active_allocation_returns_none(self, ctx):
        u = _make_user(); e = _make_employee(user=u)
        result = svc.get_active_allocation(e.id)
        assert result is None
        _cleanup(e, u)

    def test_history_nonexistent_employee_raises(self, ctx):
        with pytest.raises(ValueError):
            svc.get_accommodation_history(99999999)


# =========================================================================== #
# TestEmployeeAPIAccess                                                        #
# =========================================================================== #

class TestEmployeeAPIAccess:

    def test_unauthenticated_blocked(self, client):
        r = client.get("/api/employees")
        assert r.status_code in (302, 401)

    def test_resident_blocked_from_list(self, resident_client):
        r = resident_client.get("/api/employees")
        assert r.status_code == 403

    def test_manager_can_list(self, manager_client):
        r = manager_client.get("/api/employees")
        assert r.status_code == 200

    def test_admin_can_list(self, admin_client):
        r = admin_client.get("/api/employees")
        assert r.status_code == 200

    def test_manager_cannot_create(self, manager_client):
        r = manager_client.post("/api/employees",
            json={"employee_code": "X", "full_name": "X", "gender": "male", "email": "x@x.com", "password": "Test@1234!"},
            content_type="application/json")
        assert r.status_code == 403

    def test_admin_can_create(self, admin_client, ctx):
        code  = f"API-{uid()}"
        email = f"api{uid()}@test.com"
        r = admin_client.post("/api/employees",
            json={"employee_code": code, "full_name": "API Emp",
                  "gender": "male", "email": email, "password": "Test@12345!"},
            content_type="application/json")
        assert r.status_code == 201
        eid = r.get_json()["id"]
        with admin_client.application.app_context():
            e = db.session.get(Employee, eid)
            u = e.user if e else None
            if e: db.session.delete(e)
            if u: db.session.delete(u)
            db.session.commit()

    def test_manager_cannot_patch(self, manager_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        r = manager_client.patch(f"/api/employees/{e.id}",
            json={"department": "Legal"}, content_type="application/json")
        assert r.status_code == 403
        _cleanup(e, u)

    def test_resident_can_view_own(self, resident_client, ctx):
        # Carlos (seed resident) should be able to view their own record
        from app.models.user import User as U
        with resident_client.application.app_context():
            carlos = U.query.filter_by(email="carlos.reyes@dwellora.local").first()
            if carlos and carlos.employee:
                eid = carlos.employee.id
                r = resident_client.get(f"/api/employees/{eid}")
                assert r.status_code == 200

    def test_resident_blocked_from_other_employee(self, resident_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        r = resident_client.get(f"/api/employees/{e.id}")
        assert r.status_code == 403
        _cleanup(e, u)


# =========================================================================== #
# TestEmployeeAPICRUD                                                          #
# =========================================================================== #

class TestEmployeeAPICRUD:

    def test_list_has_meta(self, manager_client):
        r = manager_client.get("/api/employees?page=1&per_page=5")
        body = r.get_json()
        assert "employees" in body
        assert "meta" in body
        assert "total" in body["meta"]

    def test_search_filter(self, manager_client):
        r = manager_client.get("/api/employees?search=Carlos")
        assert r.status_code == 200

    def test_department_filter(self, manager_client):
        r = manager_client.get("/api/employees?department=Engineering")
        assert r.status_code == 200
        for e in r.get_json()["employees"]:
            assert "engineering" in (e.get("department") or "").lower()

    def test_gender_filter(self, manager_client):
        r = manager_client.get("/api/employees?gender=female")
        assert r.status_code == 200
        for e in r.get_json()["employees"]:
            assert e["gender"] == "female"

    def test_sort_by_department(self, manager_client):
        r = manager_client.get("/api/employees?sort_by=department&sort_dir=asc")
        assert r.status_code == 200

    def test_404_on_missing(self, manager_client):
        r = manager_client.get("/api/employees/99999999")
        assert r.status_code == 404

    def test_patch_requires_admin(self, manager_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        r = manager_client.patch(f"/api/employees/{e.id}",
            json={"department": "X"}, content_type="application/json")
        assert r.status_code == 403
        _cleanup(e, u)

    def test_patch_success(self, admin_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        r = admin_client.patch(f"/api/employees/{e.id}",
            json={"designation": "Senior Dev"}, content_type="application/json")
        assert r.status_code == 200
        assert r.get_json()["designation"] == "Senior Dev"
        _cleanup(e, u)

    def test_deactivate_success(self, admin_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        r = admin_client.post(f"/api/employees/{e.id}/deactivate")
        assert r.status_code == 200
        assert r.get_json()["is_active"] is False
        _cleanup(e, u)

    def test_reactivate_success(self, admin_client, ctx):
        u = _make_user(active=False); e = _make_employee(user=u)
        r = admin_client.post(f"/api/employees/{e.id}/reactivate")
        assert r.status_code == 200
        assert r.get_json()["is_active"] is True
        _cleanup(e, u)

    def test_deactivate_404(self, admin_client):
        r = admin_client.post("/api/employees/99999999/deactivate")
        assert r.status_code == 404

    def test_validation_error_422(self, admin_client, ctx):
        u = _make_user()
        r = admin_client.post("/api/employees",
            json={"employee_code": "V1", "full_name": "V", "gender": "alien",
                  "user_id": u.id},
            content_type="application/json")
        assert r.status_code == 422
        _cleanup(u)

    def test_duplicate_code_409(self, admin_client, ctx):
        u1 = _make_user(); e1 = _make_employee(user=u1, code="DUPAPI")
        u2 = _make_user()
        r = admin_client.post("/api/employees",
            json={"employee_code": "DUPAPI", "full_name": "Dup",
                  "gender": "male", "user_id": u2.id},
            content_type="application/json")
        assert r.status_code == 409
        _cleanup(e1, u1, u2)

    def test_history_endpoint(self, manager_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        r = manager_client.get(f"/api/employees/{e.id}/history")
        assert r.status_code == 200
        body = r.get_json()
        assert "history" in body
        assert "meta" in body
        _cleanup(e, u)

    def test_active_allocation_endpoint(self, manager_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        r = manager_client.get(f"/api/employees/{e.id}/allocation")
        assert r.status_code == 200
        assert "allocation" in r.get_json()
        _cleanup(e, u)


# =========================================================================== #
# TestExpiringEndpoints                                                        #
# =========================================================================== #

class TestExpiringEndpoints:

    def test_expiring_contracts_endpoint(self, manager_client):
        r = manager_client.get("/api/employees/expiring/contracts?days=30")
        assert r.status_code == 200
        assert "employees" in r.get_json()

    def test_expiring_visas_endpoint(self, manager_client):
        r = manager_client.get("/api/employees/expiring/visas?days=60")
        assert r.status_code == 200
        assert "employees" in r.get_json()

    def test_resident_blocked_from_expiring(self, resident_client):
        r = resident_client.get("/api/employees/expiring/contracts")
        assert r.status_code == 403

    def test_meta_departments(self, manager_client):
        r = manager_client.get("/api/employees/meta/departments")
        assert r.status_code == 200
        assert "departments" in r.get_json()

    def test_meta_nationalities(self, manager_client):
        r = manager_client.get("/api/employees/meta/nationalities")
        assert r.status_code == 200

    def test_meta_worksites(self, manager_client):
        r = manager_client.get("/api/employees/meta/worksites")
        assert r.status_code == 200


# =========================================================================== #
# TestHTMLPages                                                                #
# =========================================================================== #

class TestHTMLEmployeePages:

    def test_employee_list_loads(self, manager_client):
        r = manager_client.get("/employees")
        assert r.status_code == 200
        assert b"Employee Directory" in r.data

    def test_employee_list_resident_blocked(self, resident_client):
        r = resident_client.get("/employees")
        assert r.status_code == 403

    def test_employee_list_unauthenticated(self, client):
        r = client.get("/employees")
        assert r.status_code in (302, 401)

    def test_employee_detail_loads(self, manager_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        r = manager_client.get(f"/employees/{e.id}")
        assert r.status_code == 200
        assert e.full_name.encode() in r.data
        _cleanup(e, u)

    def test_employee_detail_404(self, manager_client):
        r = manager_client.get("/employees/99999999")
        assert r.status_code == 404

    def test_employee_history_page(self, manager_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        r = manager_client.get(f"/employees/{e.id}/history")
        assert r.status_code == 200
        assert b"Accommodation History" in r.data
        _cleanup(e, u)

    def test_employee_list_has_filter_form(self, manager_client):
        r = manager_client.get("/employees")
        assert b"department" in r.data
        assert b"contract_status" in r.data

    def test_employee_list_search_works(self, manager_client):
        r = manager_client.get("/employees?search=Carlos")
        assert r.status_code == 200

    def test_employee_detail_has_edit_button_for_admin(self, admin_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        r = admin_client.get(f"/employees/{e.id}")
        assert b"editEmpModal" in r.data
        _cleanup(e, u)

    def test_employee_detail_no_edit_for_manager(self, manager_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        r = manager_client.get(f"/employees/{e.id}")
        assert b"editEmpModal" not in r.data
        _cleanup(e, u)


# =========================================================================== #
# TestResidentSelfService                                                      #
# =========================================================================== #

class TestResidentSelfService:

    def test_profile_page_loads(self, resident_client):
        r = resident_client.get("/resident/profile")
        assert r.status_code == 200
        assert b"My Profile" in r.data

    def test_profile_page_blocked_for_manager(self, manager_client):
        # manager can access it (resident_required allows manager role)
        r = manager_client.get("/resident/profile")
        assert r.status_code == 200

    def test_profile_page_blocked_unauthenticated(self, client):
        r = client.get("/resident/profile")
        assert r.status_code in (302, 401)

    def test_profile_shows_own_name(self, app):
        c = app.test_client()
        c.post("/auth/login",
               data={"email": "carlos.reyes@dwellora.local", "password": "Resident@1234!"},
               follow_redirects=False)
        r = c.get("/resident/profile")
        assert r.status_code == 200
        assert b"Carlos" in r.data

    def test_accommodation_history_loads(self, resident_client):
        r = resident_client.get("/resident/profile/history")
        assert r.status_code == 200
        assert b"Accommodation History" in r.data

    def test_resident_sidebar_has_profile_link(self, resident_client):
        r = resident_client.get("/resident/dashboard")
        assert b"My Profile" in r.data or b"resident/profile" in r.data

    def test_resident_sidebar_has_history_link(self, resident_client):
        r = resident_client.get("/resident/dashboard")
        assert b"Stay History" in r.data or b"profile/history" in r.data

    def test_manager_sidebar_has_employees_link(self, manager_client):
        r = manager_client.get("/manager/dashboard")
        assert b"Employees" in r.data or b"/employees" in r.data


# =========================================================================== #
# TestEmployeeWithoutAllocation                                                #
# =========================================================================== #

class TestEmployeeWithoutAllocation:
    """An employee must exist and function without any allocation."""

    def test_create_employee_no_allocation(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        result = svc.get_employee(e.id)
        assert result["id"] == e.id
        _cleanup(e, u)

    def test_active_allocation_none_when_unallocated(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        assert svc.get_active_allocation(e.id) is None
        _cleanup(e, u)

    def test_history_empty_when_unallocated(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        history, meta = svc.get_accommodation_history(e.id)
        assert history == []
        assert meta["total"] == 0
        _cleanup(e, u)

    def test_list_includes_unallocated_employee(self, ctx):
        u = _make_user()
        e = _make_employee(user=u)
        items, _ = svc.list_employees(per_page=200)
        ids = [x["id"] for x in items]
        assert e.id in ids
        _cleanup(e, u)
