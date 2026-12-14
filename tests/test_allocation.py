"""
dwellora — Phases 7–10 test suite.

Phase 7: Vacant bed search engine
Phase 8: Manager allocation (create, cancel, transfer, check-in, check-out)
Phase 9: Resident requests (submit, approve, reject, cancel)
Phase 10: Inventory handover (add item, record return)
"""

import uuid
import pytest
from datetime import date, timedelta

from app.extensions import db
from app.models.building import Building, Floor, Room, Bed
from app.models.employee import Employee
from app.models.user import User
from app.models.allocation import Allocation, AllocationRequest
from app.models.inventory import InventoryHandover
from app.services import search_service as ssvc
from app.services import allocation_service as asvc


# --------------------------------------------------------------------------- #
# Fixtures / helpers                                                           #
# --------------------------------------------------------------------------- #

def uid():
    return uuid.uuid4().hex[:8]


def _make_building(gender_policy="mixed", active=True):
    b = Building(building_name=f"TB-{uid()}", gender_policy=gender_policy, is_active=active,
                 worksite="Site-T")
    db.session.add(b); db.session.flush(); return b


def _make_floor(building_id):
    f = Floor(building_id=building_id, floor_number=1)
    db.session.add(f); db.session.flush(); return f


def _make_room(floor_id, gender="mixed", status="active", rent=1000, amenities="wifi"):
    r = Room(floor_id=floor_id, room_number=f"R{uid()[:4]}", room_type="single",
             capacity=4, gender_eligibility=gender, monthly_rent=rent,
             status=status, amenities=amenities)
    db.session.add(r); db.session.flush(); return r


def _make_bed(room_id, status="available"):
    b = Bed(room_id=room_id, bed_number=f"B{uid()[:4]}", status=status)
    db.session.add(b); db.session.flush(); return b


def _make_user(role="resident"):
    u = User(full_name=f"U{uid()}", email=f"u{uid()}@t.com", role=role)
    u.set_password("Test@12345!")
    db.session.add(u); db.session.flush(); return u


def _make_employee(user=None, gender="male"):
    if user is None:
        user = _make_user()
    e = Employee(user_id=user.id, employee_code=f"E{uid()[:6]}",
                 full_name=user.full_name, gender=gender)
    db.session.add(e); db.session.flush(); return e


def _make_allocation(employee_id, bed_id, check_in, check_out=None, status="confirmed"):
    a = Allocation(employee_id=employee_id, bed_id=bed_id,
                   check_in_date=check_in, check_out_date=check_out, status=status)
    db.session.add(a); db.session.commit(); return a


def _stack():
    """Return (building, floor, room, bed) all committed."""
    b = _make_building(); f = _make_floor(b.id)
    r = _make_room(f.id); bd = _make_bed(r.id)
    db.session.commit()
    return b, f, r, bd


def _cleanup(*objs):
    for o in objs:
        try: db.session.delete(o)
        except Exception: pass
    try: db.session.commit()
    except Exception: db.session.rollback()


TODAY  = date.today()
FUTURE = TODAY + timedelta(days=30)
PAST   = TODAY - timedelta(days=30)


# =========================================================================== #
# Phase 7 — Search engine                                                     #
# =========================================================================== #

class TestSearchEngine:

    def test_available_bed_found(self, ctx):
        b, f, r, bd = _stack()
        results, meta = ssvc.search_vacant_beds(check_in=TODAY, check_out=FUTURE,
                                                building_id=b.id)
        ids = [x["bed_id"] for x in results]
        assert bd.id in ids
        _cleanup(b)

    def test_inactive_building_excluded(self, ctx):
        b = _make_building(active=False)
        f = _make_floor(b.id); r = _make_room(f.id); bd = _make_bed(r.id)
        db.session.commit()
        results, _ = ssvc.search_vacant_beds(check_in=TODAY, check_out=FUTURE,
                                             building_id=b.id)
        ids = [x["bed_id"] for x in results]
        assert bd.id not in ids
        _cleanup(b)

    def test_maintenance_room_excluded(self, ctx):
        b = _make_building(); f = _make_floor(b.id)
        r = _make_room(f.id, status="maintenance"); bd = _make_bed(r.id)
        db.session.commit()
        results, _ = ssvc.search_vacant_beds(check_in=TODAY, check_out=FUTURE,
                                             building_id=b.id)
        assert bd.id not in [x["bed_id"] for x in results]
        _cleanup(b)

    def test_occupied_bed_excluded(self, ctx):
        b, f, r, bd = _stack()
        bd.status = "occupied"; db.session.commit()
        results, _ = ssvc.search_vacant_beds(check_in=TODAY, check_out=FUTURE,
                                             building_id=b.id)
        assert bd.id not in [x["bed_id"] for x in results]
        _cleanup(b)

    def test_allocated_bed_excluded(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        alloc = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        results, _ = ssvc.search_vacant_beds(check_in=TODAY, check_out=FUTURE,
                                             building_id=b.id)
        assert bd.id not in [x["bed_id"] for x in results]
        _cleanup(alloc, e, u, b)

    def test_future_allocation_does_not_block_earlier_range(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        far = TODAY + timedelta(days=200)
        alloc = _make_allocation(e.id, bd.id, far, far + timedelta(days=10))
        # Query a range before the allocation
        results, _ = ssvc.search_vacant_beds(
            check_in=TODAY, check_out=TODAY + timedelta(days=5),
            building_id=b.id)
        assert bd.id in [x["bed_id"] for x in results]
        _cleanup(alloc, e, u, b)

    def test_gender_filter_male_only(self, ctx):
        b = _make_building(); f = _make_floor(b.id)
        r_male   = _make_room(f.id, gender="male");   bd_male   = _make_bed(r_male.id)
        r_female = _make_room(f.id, gender="female"); bd_female = _make_bed(r_female.id)
        db.session.commit()
        results, _ = ssvc.search_vacant_beds(check_in=TODAY, gender_eligibility="male",
                                             building_id=b.id)
        ids = [x["bed_id"] for x in results]
        assert bd_male.id in ids
        assert bd_female.id not in ids
        _cleanup(b)

    def test_max_rent_filter(self, ctx):
        b = _make_building(); f = _make_floor(b.id)
        r_cheap = _make_room(f.id, rent=500);  bd_cheap = _make_bed(r_cheap.id)
        r_pricey = _make_room(f.id, rent=2000); bd_pricey = _make_bed(r_pricey.id)
        db.session.commit()
        from decimal import Decimal
        results, _ = ssvc.search_vacant_beds(check_in=TODAY, max_rent=Decimal("1000"))
        ids = [x["bed_id"] for x in results]
        assert bd_cheap.id in ids
        assert bd_pricey.id not in ids
        _cleanup(b)

    def test_amenities_filter(self, ctx):
        b = _make_building(); f = _make_floor(b.id)
        r_wifi = _make_room(f.id, amenities="wifi, ac"); bd_wifi = _make_bed(r_wifi.id)
        r_bare = _make_room(f.id, amenities="locker");   bd_bare = _make_bed(r_bare.id)
        db.session.commit()
        results, _ = ssvc.search_vacant_beds(check_in=TODAY, amenities=["wifi"])
        ids = [x["bed_id"] for x in results]
        assert bd_wifi.id in ids
        assert bd_bare.id not in ids
        _cleanup(b)

    def test_building_filter(self, ctx):
        b1 = _make_building(); f1 = _make_floor(b1.id); r1 = _make_room(f1.id); bd1 = _make_bed(r1.id)
        b2 = _make_building(); f2 = _make_floor(b2.id); r2 = _make_room(f2.id); bd2 = _make_bed(r2.id)
        db.session.commit()
        results, _ = ssvc.search_vacant_beds(check_in=TODAY, building_id=b1.id)
        ids = [x["bed_id"] for x in results]
        assert bd1.id in ids
        assert bd2.id not in ids
        _cleanup(b1, b2)

    def test_invalid_dates_raise(self, ctx):
        with pytest.raises(ValueError, match="after"):
            ssvc.search_vacant_beds(check_in=FUTURE, check_out=TODAY)

    def test_pagination_meta(self, ctx):
        _, meta = ssvc.search_vacant_beds(check_in=TODAY, page=1, per_page=5)
        assert "total" in meta
        assert meta["per_page"] == 5

    def test_result_has_expected_keys(self, ctx):
        b, f, r, bd = _stack()
        results, _ = ssvc.search_vacant_beds(check_in=TODAY)
        item = next((x for x in results if x["bed_id"] == bd.id), None)
        if item:
            for key in ("bed_id","bed_number","room_number","room_type",
                        "monthly_rent","building_name","gender_eligibility","amenities"):
                assert key in item
        _cleanup(b)

    def test_is_bed_available_true(self, ctx):
        b, f, r, bd = _stack()
        assert ssvc.is_bed_available(bd.id, TODAY, FUTURE) is True
        _cleanup(b)

    def test_is_bed_available_false_allocated(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        alloc = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        assert ssvc.is_bed_available(bd.id, TODAY, FUTURE) is False
        _cleanup(alloc, e, u, b)

    def test_is_bed_available_inactive_building(self, ctx):
        b = _make_building(active=False)
        f = _make_floor(b.id); r = _make_room(f.id); bd = _make_bed(r.id)
        db.session.commit()
        assert ssvc.is_bed_available(bd.id, TODAY, FUTURE) is False
        _cleanup(b)


# =========================================================================== #
# Phase 8 — Allocation lifecycle                                              #
# =========================================================================== #

class TestAllocationLifecycle:

    def test_create_allocation(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = asvc.create_allocation(e.id, bd.id, TODAY, FUTURE, u.id)
        assert a["status"] == "confirmed"
        assert a["bed_id"] == bd.id
        _cleanup(db.session.get(Allocation, a["id"]), e, u, b)

    def test_duplicate_employee_allocation_blocked(self, ctx):
        b, f, r, bd = _stack()
        b2 = _make_building(); f2 = _make_floor(b2.id); r2 = _make_room(f2.id); bd2 = _make_bed(r2.id)
        db.session.commit()
        u = _make_user(); e = _make_employee(user=u)
        a1 = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        with pytest.raises(ValueError, match="already has an active"):
            asvc.create_allocation(e.id, bd2.id, TODAY, FUTURE, u.id)
        _cleanup(a1, e, u, b, b2)

    def test_checkout_before_checkin_blocked(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        with pytest.raises(ValueError, match="after"):
            asvc.create_allocation(e.id, bd.id, FUTURE, TODAY, u.id)
        _cleanup(e, u, b)

    def test_inactive_building_blocked(self, ctx):
        b = _make_building(active=False); f = _make_floor(b.id)
        r = _make_room(f.id); bd = _make_bed(r.id); db.session.commit()
        u = _make_user(); e = _make_employee(user=u)
        with pytest.raises(ValueError, match="inactive"):
            asvc.create_allocation(e.id, bd.id, TODAY, FUTURE, u.id)
        _cleanup(e, u, b)

    def test_maintenance_room_blocked(self, ctx):
        b = _make_building(); f = _make_floor(b.id)
        r = _make_room(f.id, status="maintenance"); bd = _make_bed(r.id); db.session.commit()
        u = _make_user(); e = _make_employee(user=u)
        with pytest.raises(ValueError, match="not active"):
            asvc.create_allocation(e.id, bd.id, TODAY, FUTURE, u.id)
        _cleanup(e, u, b)

    def test_checkin_and_transfer_blocked_when_room_under_maintenance(self, ctx):
        b, f, r, bd = _stack()
        r2 = _make_room(f.id, status="maintenance")
        bd2 = _make_bed(r2.id)
        db.session.commit()
        u = _make_user(); e = _make_employee(user=u)
        a = asvc.create_allocation(e.id, bd.id, TODAY, FUTURE, u.id)

        # Transfer into room under maintenance must be rejected
        with pytest.raises(ValueError, match="not active"):
            asvc.transfer_resident(a["id"], bd2.id, TODAY, FUTURE, u.id, "Move")

        # Putting already-confirmed room under maintenance blocks check-in
        r.status = "maintenance"
        db.session.commit()
        with pytest.raises(ValueError, match="not active"):
            asvc.confirm_checkin(a["id"], u.id)

        _cleanup(db.session.get(Allocation, a["id"]), e, u, b)

    def test_checkin(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = asvc.create_allocation(e.id, bd.id, TODAY, FUTURE, u.id)
        a2 = asvc.confirm_checkin(a["id"], u.id)
        assert a2["status"] == "checked_in"
        assert a2["actual_check_in"] is not None
        db.session.expire_all()
        assert db.session.get(Bed, bd.id).status == "occupied"
        _cleanup(db.session.get(Allocation, a["id"]), e, u, b)

    def test_checkout(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = asvc.create_allocation(e.id, bd.id, TODAY, FUTURE, u.id)
        asvc.confirm_checkin(a["id"], u.id)
        a2 = asvc.confirm_checkout(a["id"], u.id)
        assert a2["status"] == "checked_out"
        db.session.expire_all()
        assert db.session.get(Bed, bd.id).status == "available"
        _cleanup(db.session.get(Allocation, a["id"]), e, u, b)

    def test_cancel_allocation(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = asvc.create_allocation(e.id, bd.id, TODAY, FUTURE, u.id)
        a2 = asvc.cancel_allocation(a["id"], u.id, "Test cancel")
        assert a2["status"] == "cancelled"
        _cleanup(db.session.get(Allocation, a["id"]), e, u, b)

    def test_transfer(self, ctx):
        b, f, r, bd = _stack()
        bd2 = _make_bed(r.id); db.session.commit()
        u = _make_user(); e = _make_employee(user=u)
        a = asvc.create_allocation(e.id, bd.id, TODAY, FUTURE, u.id)
        asvc.confirm_checkin(a["id"], u.id)
        transfer_date = TODAY + timedelta(days=10)
        new_a = asvc.transfer_resident(a["id"], bd2.id, transfer_date, FUTURE + timedelta(days=5), u.id, "Better room")
        assert new_a["bed_id"] == bd2.id
        assert new_a["status"] == "confirmed"
        db.session.expire_all()
        old = db.session.get(Allocation, a["id"])
        assert old.status == "checked_out"
        _cleanup(db.session.get(Allocation, new_a["id"]), old, e, u, b)

    def test_overlap_same_bed_blocked(self, ctx):
        b, f, r, bd = _stack()
        u1 = _make_user(); e1 = _make_employee(user=u1)
        u2 = _make_user(); e2 = _make_employee(user=u2)
        a1 = _make_allocation(e1.id, bd.id, TODAY, FUTURE)
        with pytest.raises(ValueError, match="not available"):
            asvc.create_allocation(e2.id, bd.id, TODAY + timedelta(days=5), FUTURE, u2.id)
        _cleanup(a1, e1, u1, e2, u2, b)

    def test_history_written_on_creation(self, ctx):
        from app.models.allocation import AllocationHistory
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = asvc.create_allocation(e.id, bd.id, TODAY, FUTURE, u.id)
        hist = AllocationHistory.query.filter_by(allocation_id=a["id"]).all()
        assert len(hist) >= 1
        assert hist[0].new_status == "confirmed"
        _cleanup(db.session.get(Allocation, a["id"]), e, u, b)

    def test_list_allocations(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        items, meta = asvc.list_allocations(employee_id=e.id)
        assert any(x["id"] == a.id for x in items)
        _cleanup(a, e, u, b)

    def test_get_allocation(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        result = asvc.get_allocation(a.id)
        assert result["id"] == a.id
        _cleanup(a, e, u, b)

    def test_get_nonexistent_raises(self, ctx):
        with pytest.raises(ValueError):
            asvc.get_allocation(99999999)


# =========================================================================== #
# Phase 9 — Allocation requests                                               #
# =========================================================================== #

class TestAllocationRequests:

    def test_submit_request(self, ctx):
        u = _make_user(); e = _make_employee(user=u)
        b = _make_building(); db.session.commit()
        req = asvc.submit_request(e.id, b.id, "single", TODAY, FUTURE, "Ground floor please", None)
        assert req["status"] == "pending"
        assert req["employee_id"] == e.id
        _cleanup(db.session.get(AllocationRequest, req["id"]), e, u, b)

    def test_duplicate_pending_request_blocked(self, ctx):
        u = _make_user(); e = _make_employee(user=u)
        b = _make_building(); db.session.commit()
        req = asvc.submit_request(e.id, b.id, "single", TODAY, FUTURE, None, None)
        with pytest.raises(ValueError, match="pending request"):
            asvc.submit_request(e.id, b.id, "double", TODAY, FUTURE, None, None)
        _cleanup(db.session.get(AllocationRequest, req["id"]), e, u, b)

    def test_bad_request_dates_blocked(self, ctx):
        u = _make_user(); e = _make_employee(user=u)
        b = _make_building(); db.session.commit()
        with pytest.raises(ValueError, match="after"):
            asvc.submit_request(e.id, b.id, None, FUTURE, TODAY, None, None)
        _cleanup(e, u, b)

    def test_cancel_request(self, ctx):
        u = _make_user(); e = _make_employee(user=u)
        b = _make_building(); db.session.commit()
        req = asvc.submit_request(e.id, b.id, None, TODAY, FUTURE, None, None)
        result = asvc.cancel_request(req["id"], e.id)
        assert result["status"] == "cancelled"
        _cleanup(db.session.get(AllocationRequest, req["id"]), e, u, b)

    def test_cancel_wrong_employee_blocked(self, ctx):
        u1 = _make_user(); e1 = _make_employee(user=u1)
        u2 = _make_user(); e2 = _make_employee(user=u2)
        b = _make_building(); db.session.commit()
        req = asvc.submit_request(e1.id, b.id, None, TODAY, FUTURE, None, None)
        with pytest.raises(ValueError, match="own"):
            asvc.cancel_request(req["id"], e2.id)
        _cleanup(db.session.get(AllocationRequest, req["id"]), e1, u1, e2, u2, b)

    def test_approve_request(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        mgr = _make_user(role="manager")
        req = asvc.submit_request(e.id, b.id, None, TODAY, FUTURE, None, None)
        result = asvc.approve_request(req["id"], mgr.id, bd.id, TODAY, FUTURE)
        assert result["request"]["status"] == "approved"
        assert result["allocation"]["status"] == "confirmed"
        alloc_id = result["allocation"]["id"]
        _cleanup(db.session.get(Allocation, alloc_id),
                 db.session.get(AllocationRequest, req["id"]), e, u, mgr, b)

    def test_approve_unavailable_bed_blocked(self, ctx):
        b, f, r, bd = _stack()
        u1 = _make_user(); e1 = _make_employee(user=u1)
        u2 = _make_user(); e2 = _make_employee(user=u2)
        mgr = _make_user(role="manager")
        # Allocate the bed first
        a = _make_allocation(e1.id, bd.id, TODAY, FUTURE)
        req = asvc.submit_request(e2.id, b.id, None, TODAY, FUTURE, None, None)
        with pytest.raises(ValueError, match="not available"):
            asvc.approve_request(req["id"], mgr.id, bd.id, TODAY, FUTURE)
        _cleanup(a, db.session.get(AllocationRequest, req["id"]),
                 e1, u1, e2, u2, mgr, b)

    def test_reject_request(self, ctx):
        u = _make_user(); e = _make_employee(user=u)
        b = _make_building(); db.session.commit()
        mgr = _make_user(role="manager")
        req = asvc.submit_request(e.id, b.id, None, TODAY, FUTURE, None, None)
        result = asvc.reject_request(req["id"], mgr.id, "No vacancy available")
        assert result["status"] == "rejected"
        assert result["rejection_reason"] == "No vacancy available"
        _cleanup(db.session.get(AllocationRequest, req["id"]), e, u, mgr, b)

    def test_reject_short_reason_blocked(self, ctx):
        u = _make_user(); e = _make_employee(user=u)
        b = _make_building(); db.session.commit()
        mgr = _make_user(role="manager")
        req = asvc.submit_request(e.id, b.id, None, TODAY, FUTURE, None, None)
        with pytest.raises(ValueError, match="5 characters"):
            asvc.reject_request(req["id"], mgr.id, "No")
        _cleanup(db.session.get(AllocationRequest, req["id"]), e, u, mgr, b)

    def test_list_requests(self, ctx):
        u = _make_user(); e = _make_employee(user=u)
        b = _make_building(); db.session.commit()
        req = asvc.submit_request(e.id, b.id, None, TODAY, FUTURE, None, None)
        items, meta = asvc.list_requests(employee_id=e.id)
        assert any(x["id"] == req["id"] for x in items)
        _cleanup(db.session.get(AllocationRequest, req["id"]), e, u, b)


# =========================================================================== #
# Phase 10 — Inventory handover                                               #
# =========================================================================== #

class TestInventoryHandover:

    def test_add_handover_item(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        item = asvc.add_handover_item(a.id, "Room Key", 1, "good", TODAY, None, e.id, True)
        assert item["item_name"] == "Room Key"
        assert item["condition_at_handover"] == "good"
        _cleanup(a, e, u, b)

    def test_add_item_bad_condition_blocked(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        with pytest.raises(ValueError, match="condition"):
            asvc.add_handover_item(a.id, "Key", 1, "perfect", TODAY, None, e.id)
        _cleanup(a, e, u, b)

    def test_record_return(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        item = asvc.add_handover_item(a.id, "Mattress", 1, "good", TODAY, None, e.id)
        returned = asvc.record_return(item["id"], "fair", FUTURE, "Minor wear")
        assert returned["condition_at_return"] == "fair"
        assert returned["return_date"] == str(FUTURE)
        _cleanup(a, e, u, b)

    def test_list_handovers(self, ctx):
        b, f, r, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        asvc.add_handover_item(a.id, "Pillow", 2, "good", TODAY, None, e.id)
        asvc.add_handover_item(a.id, "Blanket", 1, "good", TODAY, None, e.id)
        items = asvc.list_handovers(a.id)
        assert len(items) == 2
        _cleanup(a, e, u, b)


# =========================================================================== #
# API access control                                                           #
# =========================================================================== #

class TestSearchAPI:

    def test_unauthenticated_blocked(self, client):
        r = client.get("/api/beds/search?check_in=2025-06-01")
        assert r.status_code in (302, 401)

    def test_resident_can_search(self, resident_client):
        r = resident_client.get("/api/beds/search?check_in=2025-06-01")
        assert r.status_code == 200

    def test_manager_can_search(self, manager_client):
        r = manager_client.get("/api/beds/search?check_in=2025-06-01")
        assert r.status_code == 200

    def test_missing_checkin_400(self, manager_client):
        r = manager_client.get("/api/beds/search")
        assert r.status_code == 400

    def test_invalid_date_400(self, manager_client):
        r = manager_client.get("/api/beds/search?check_in=not-a-date")
        assert r.status_code == 400

    def test_response_has_beds_and_meta(self, manager_client):
        r = manager_client.get("/api/beds/search?check_in=2025-06-01&check_out=2025-06-30")
        assert r.status_code == 200
        body = r.get_json()
        assert "beds" in body
        assert "meta" in body

    def test_gender_filter_param(self, manager_client):
        r = manager_client.get("/api/beds/search?check_in=2025-06-01&gender_eligibility=male")
        assert r.status_code == 200
        for bed in r.get_json()["beds"]:
            assert bed["gender_eligibility"] in ("male", "mixed")


class TestAllocationAPI:

    def test_resident_blocked_from_create(self, resident_client):
        r = resident_client.post("/api/allocations",
            json={"employee_id":1,"bed_id":1,"check_in_date":"2025-06-01"},
            content_type="application/json")
        assert r.status_code == 403

    def test_manager_can_list_allocations(self, manager_client):
        r = manager_client.get("/api/allocations")
        assert r.status_code == 200
        assert "allocations" in r.get_json()

    def test_manager_can_create_allocation(self, manager_client, ctx):
        b, f, r_obj, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        resp = manager_client.post("/api/allocations",
            json={"employee_id": e.id, "bed_id": bd.id,
                  "check_in_date": str(TODAY), "check_out_date": str(FUTURE)},
            content_type="application/json")
        assert resp.status_code == 201
        aid = resp.get_json()["id"]
        _cleanup(db.session.get(Allocation, aid), e, u, b)

    def test_resident_can_view_own_allocation(self, app, ctx):
        b, f, r_obj, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        c = app.test_client()
        c.post("/auth/login", data={"email": u.email, "password": "Test@12345!"})
        resp = c.get(f"/api/allocations/{a.id}")
        assert resp.status_code == 200
        _cleanup(a, e, u, b)

    def test_resident_blocked_from_other_allocation(self, resident_client, ctx):
        b, f, r_obj, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        resp = resident_client.get(f"/api/allocations/{a.id}")
        assert resp.status_code == 403
        _cleanup(a, e, u, b)

    def test_404_on_missing_allocation(self, manager_client):
        r = manager_client.get("/api/allocations/99999999")
        assert r.status_code == 404

    def test_checkin_endpoint(self, manager_client, ctx):
        b, f, r_obj, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        resp = manager_client.post(f"/api/allocations/{a.id}/checkin")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "checked_in"
        _cleanup(a, e, u, b)

    def test_checkout_endpoint(self, manager_client, ctx):
        b, f, r_obj, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        manager_client.post(f"/api/allocations/{a.id}/checkin")
        resp = manager_client.post(f"/api/allocations/{a.id}/checkout")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "checked_out"
        _cleanup(a, e, u, b)

    def test_cancel_endpoint(self, manager_client, ctx):
        b, f, r_obj, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        resp = manager_client.post(f"/api/allocations/{a.id}/cancel",
            json={"reason":"Test"}, content_type="application/json")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "cancelled"
        _cleanup(a, e, u, b)

    def test_transfer_endpoint(self, manager_client, ctx):
        b, f, r_obj, bd = _stack()
        bd2 = _make_bed(r_obj.id); db.session.commit()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        manager_client.post(f"/api/allocations/{a.id}/checkin")
        resp = manager_client.post("/api/allocations/transfer",
            json={"allocation_id": a.id, "new_bed_id": bd2.id,
                  "transfer_date": str(TODAY + timedelta(days=5))},
            content_type="application/json")
        assert resp.status_code == 201
        new_id = resp.get_json()["id"]
        _cleanup(db.session.get(Allocation, new_id), a, e, u, b)


class TestRequestsAPI:

    def test_resident_can_submit_request(self, app, ctx):
        b = _make_building(); db.session.commit()
        u = _make_user(); e = _make_employee(user=u)
        c = app.test_client()
        c.post("/auth/login", data={"email": u.email, "password": "Test@12345!"})
        resp = c.post("/api/allocation-requests",
            json={"requested_check_in": str(TODAY), "requested_check_out": str(FUTURE)},
            content_type="application/json")
        assert resp.status_code == 201
        rid = resp.get_json()["id"]
        _cleanup(db.session.get(AllocationRequest, rid), e, u, b)

    def test_unauthenticated_blocked(self, client):
        r = client.post("/api/allocation-requests", json={}, content_type="application/json")
        assert r.status_code in (302, 401)

    def test_manager_can_list_all_requests(self, manager_client):
        r = manager_client.get("/api/allocation-requests")
        assert r.status_code == 200
        assert "requests" in r.get_json()

    def test_manager_can_reject(self, manager_client, ctx):
        u = _make_user(); e = _make_employee(user=u)
        b = _make_building(); db.session.commit()
        req = asvc.submit_request(e.id, b.id, None, TODAY, FUTURE, None, None)
        resp = manager_client.post(f"/api/allocation-requests/{req['id']}/reject",
            json={"reason": "No availability at this time"},
            content_type="application/json")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "rejected"
        _cleanup(db.session.get(AllocationRequest, req["id"]), e, u, b)

    def test_manager_can_approve(self, manager_client, ctx):
        b, f, r_obj, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        req = asvc.submit_request(e.id, b.id, None, TODAY, FUTURE, None, None)
        resp = manager_client.post(f"/api/allocation-requests/{req['id']}/approve",
            json={"bed_id": bd.id, "check_in_date": str(TODAY), "check_out_date": str(FUTURE)},
            content_type="application/json")
        assert resp.status_code == 200
        result = resp.get_json()
        assert result["request"]["status"] == "approved"
        _cleanup(db.session.get(Allocation, result["allocation"]["id"]),
                 db.session.get(AllocationRequest, req["id"]), e, u, b)

    def test_404_on_missing_request(self, manager_client):
        r = manager_client.get("/api/allocation-requests/99999999")
        assert r.status_code == 404


class TestInventoryAPI:

    def test_add_inventory_item(self, manager_client, ctx):
        b, f, r_obj, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        resp = manager_client.post(f"/api/allocations/{a.id}/inventory",
            json={"item_name":"Key","quantity":1,"condition":"good","handover_date":str(TODAY)},
            content_type="application/json")
        assert resp.status_code == 201
        assert resp.get_json()["item_name"] == "Key"
        _cleanup(a, e, u, b)

    def test_list_inventory(self, manager_client, ctx):
        b, f, r_obj, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        asvc.add_handover_item(a.id,"Pillow",1,"good",TODAY,None,e.id)
        resp = manager_client.get(f"/api/allocations/{a.id}/inventory")
        assert resp.status_code == 200
        assert len(resp.get_json()["items"]) == 1
        _cleanup(a, e, u, b)

    def test_record_return_endpoint(self, manager_client, ctx):
        b, f, r_obj, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        item = asvc.add_handover_item(a.id,"Blanket",1,"good",TODAY,None,e.id)
        resp = manager_client.patch(f"/api/inventory/{item['id']}/return",
            json={"condition_at_return":"fair","return_date":str(FUTURE)},
            content_type="application/json")
        assert resp.status_code == 200
        assert resp.get_json()["condition_at_return"] == "fair"
        _cleanup(a, e, u, b)

    def test_resident_can_view_own_inventory(self, app, ctx):
        b, f, r_obj, bd = _stack()
        u = _make_user(); e = _make_employee(user=u)
        a = _make_allocation(e.id, bd.id, TODAY, FUTURE)
        c = app.test_client()
        c.post("/auth/login", data={"email": u.email, "password": "Test@12345!"})
        resp = c.get(f"/api/allocations/{a.id}/inventory")
        assert resp.status_code == 200
        _cleanup(a, e, u, b)


class TestHTMLPages:

    def test_search_page_loads(self, manager_client):
        r = manager_client.get("/beds/search")
        assert r.status_code == 200
        assert b"Find Available Beds" in r.data

    def test_allocation_list_page(self, manager_client):
        r = manager_client.get("/allocations")
        assert r.status_code == 200
        assert b"Allocations" in r.data

    def test_allocation_detail_404(self, manager_client):
        r = manager_client.get("/allocations/99999999")
        assert r.status_code == 404

    def test_requests_dashboard_loads(self, manager_client):
        r = manager_client.get("/allocation-requests")
        assert r.status_code == 200
        assert b"Requests" in r.data

    def test_resident_my_allocation_page(self, resident_client):
        r = resident_client.get("/resident/my-allocation")
        assert r.status_code == 200

    def test_resident_my_requests_page(self, resident_client):
        r = resident_client.get("/resident/my-requests")
        assert r.status_code == 200

    def test_manager_sidebar_has_allocation_link(self, manager_client):
        r = manager_client.get("/manager/dashboard")
        assert b"Allocations" in r.data

    def test_resident_sidebar_has_my_room_link(self, resident_client):
        r = resident_client.get("/resident/dashboard")
        assert b"My Room" in r.data or b"my-allocation" in r.data


class TestResidentFilterAndDirectApprove:

    @staticmethod
    def _login_client(app, email, password):
        from flask import g as _flask_g
        _flask_g.pop("_login_user", None)
        c = app.test_client()
        c.post("/auth/login", data={"email": email, "password": password}, follow_redirects=False)
        _flask_g.pop("_login_user", None)
        return c

    def test_resident_search_filters_and_chosen_bed_direct_approve(self, app, ctx):
        from flask import g as _flask_g

        b_male = _make_building(gender_policy="male")
        f_m = _make_floor(b_male.id)
        rm_m = _make_room(f_m.id, gender="male", rent=900, amenities="wifi,ac")
        bed_m = _make_bed(rm_m.id)

        b_fem = _make_building(gender_policy="female")
        f_f = _make_floor(b_fem.id)
        rm_f = _make_room(f_f.id, gender="female", rent=900, amenities="wifi,ac")
        bed_f = _make_bed(rm_f.id)

        u_res = _make_user("resident")
        e_res = _make_employee(u_res, gender="male")
        db.session.commit()

        c_res = self._login_client(app, u_res.email, "Test@12345!")
        # Search for female building as male resident -> blocked by resident gender eligibility
        r_f = c_res.get(f"/api/beds/search?check_in={TODAY}&check_out={FUTURE}&building_id={b_fem.id}")
        assert r_f.status_code == 200
        assert [x["bed_id"] for x in r_f.get_json()["beds"]] == []

        # Search matching building + amenities + max_rent -> returns bed_m
        r_m = c_res.get(
            f"/api/beds/search?check_in={TODAY}&check_out={FUTURE}&building_id={b_male.id}&max_rent=950&amenities=wifi,ac"
        )
        assert r_m.status_code == 200
        assert bed_m.id in [x["bed_id"] for x in r_m.get_json()["beds"]]

        # Resident submits request for bed_m
        _flask_g.pop("_login_user", None)
        r_sub = c_res.post(
            "/api/allocation-requests",
            json={
                "requested_check_in": str(TODAY),
                "requested_check_out": str(FUTURE),
                "requested_bed_id": bed_m.id,
            },
            content_type="application/json",
        )
        assert r_sub.status_code == 201
        req = r_sub.get_json()
        assert req["requested_bed_id"] == bed_m.id
        assert req["requested_bed_room"] == rm_m.room_number
        assert req["requested_bed_building"] == b_male.building_name

        # Manager sees chosen bed in /allocation-requests HTML and can approve directly without re-searching bed_id
        c_mgr = self._login_client(app, "manager@dwellora.local", "Manager@1234!")
        r_html = c_mgr.get("/allocation-requests")
        assert r_html.status_code == 200
        assert f'data-bed-id="{bed_m.id}"'.encode() in r_html.data

        _flask_g.pop("_login_user", None)
        r_app = c_mgr.post(
            f"/api/allocation-requests/{req['id']}/approve",
            json={},
            content_type="application/json",
        )
        assert r_app.status_code == 200
        res_json = r_app.get_json()
        assert res_json["request"]["status"] == "approved"
        assert res_json["allocation"]["bed_id"] == bed_m.id

        alloc_obj = db.session.get(Allocation, res_json["allocation"]["id"])
        req_obj = db.session.get(AllocationRequest, req["id"])
        _cleanup(alloc_obj, req_obj, e_res, u_res, b_male, b_fem)

    def test_admin_sidebar_consistent_and_edit_user_works(self, app, ctx):
        from flask import g as _flask_g

        c_admin = self._login_client(app, "admin@dwellora.local", "Admin@1234!")
        for path in ("/admin/dashboard", "/employees", "/allocations", "/allocation-requests", "/admin/maintenance", "/admin/technicians", "/admin/notifications"):
            _flask_g.pop("_login_user", None)
            resp = c_admin.get(path)
            assert resp.status_code == 200, f"{path} failed"
            assert b'id="adminSidebar"' in resp.data, f"{path} reshuffled away from adminSidebar"
            assert b'id="managerSidebar"' not in resp.data

        u = _make_user("resident")
        e = _make_employee(u, gender="male")
        db.session.commit()

        new_email = f"edited_{uid()}@t.com"
        _flask_g.pop("_login_user", None)
        r_edit = c_admin.post(
            f"/admin/users/{u.id}/edit",
            data={
                "full_name": "Updated Name",
                "email": new_email,
                "employee_code": e.employee_code,
                "department": "Logistics",
                "worksite": "Port Terminal",
                "gender": "male",
            },
            follow_redirects=False,
        )
        assert r_edit.status_code == 302
        db.session.expire_all()
        u_db = db.session.get(User, u.id)
        e_db = db.session.get(Employee, e.id)
        assert u_db.full_name == "Updated Name"
        assert u_db.email == new_email
        assert e_db.department == "Logistics"
        assert e_db.worksite == "Port Terminal"

        # Non-admin blocked from editing user
        c_res = self._login_client(app, "carlos.reyes@dwellora.local", "Resident@1234!")
        assert c_res.post(f"/admin/users/{u.id}/edit", data={"full_name": "Hack", "email": new_email}).status_code == 403

        _cleanup(e_db, u_db)

    def test_resident_profile_lists_all_bookings_and_requests(self, app, ctx):
        from flask import g as _flask_g

        b1, f1, rm1, bed1 = _stack()
        b2, f2, rm2, bed2 = _stack()
        u_res = _make_user("resident")
        e_res = _make_employee(u_res, gender="male")
        db.session.commit()

        a_past = _make_allocation(e_res.id, bed1.id, PAST, PAST + timedelta(days=10), status="checked_out")
        a_cur = _make_allocation(e_res.id, bed2.id, TODAY, FUTURE, status="checked_in")
        req_obj = AllocationRequest(
            employee_id=e_res.id,
            preferred_building_id=b2.id,
            requested_bed_id=bed2.id,
            requested_check_in=TODAY,
            requested_check_out=FUTURE,
            status="approved",
        )
        db.session.add(req_obj)
        db.session.commit()

        c_res = self._login_client(app, u_res.email, "Test@12345!")
        r_prof = c_res.get("/resident/profile")
        assert r_prof.status_code == 200
        assert rm1.room_number.encode() in r_prof.data
        assert rm2.room_number.encode() in r_prof.data
        assert str(PAST).encode() in r_prof.data
        assert str(TODAY).encode() in r_prof.data
        assert b"All Bookings" in r_prof.data

        _cleanup(req_obj, a_past, a_cur, e_res, u_res, b1, b2)
