"""
dwellora — Phase 5 Smart Space Explorer test suite.

Coverage:
  - Service layer: building_overview, floor_explorer, room_explorer, bed_detail
  - Date-range availability logic (occupied bed not visible as available)
  - API endpoints: RBAC, happy paths, 404s
  - Navigation: buildings → floors → rooms → beds
  - HTML page rendering
"""

import uuid
import pytest
from datetime import date, timedelta

from app.extensions import db
from app.models.building import Building, Floor, Room, Bed
from app.models.employee import Employee
from app.models.allocation import Allocation
from app.models.user import User
from app.services import explorer_service as svc


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

def uid():
    return uuid.uuid4().hex[:8]


def _make_building(name=None, active=True):
    b = Building(building_name=name or f"ExplB-{uid()}", gender_policy="mixed", is_active=active)
    db.session.add(b); db.session.commit(); return b


def _make_floor(building_id, floor_number=1):
    f = Floor(building_id=building_id, floor_number=floor_number, floor_name=f"FL{floor_number}")
    db.session.add(f); db.session.commit(); return f


def _make_room(floor_id, room_number=None, capacity=4, status="active"):
    r = Room(
        floor_id=floor_id, room_number=room_number or f"R{uid()[:4]}",
        room_type="single", capacity=capacity, gender_eligibility="mixed",
        monthly_rent=1000, status=status, amenities="wifi, ac",
    )
    db.session.add(r); db.session.commit(); return r


def _make_bed(room_id, bed_number=None, status="available"):
    b = Bed(room_id=room_id, bed_number=bed_number or f"B{uid()[:4]}", status=status)
    db.session.add(b); db.session.commit(); return b


def _make_employee():
    u = User(full_name=f"Emp {uid()}", email=f"emp{uid()}@test.com", role="resident")
    u.set_password("Test@12345!")
    db.session.add(u); db.session.flush()
    e = Employee(user_id=u.id, employee_code=f"EMP{uid()}", full_name=u.full_name, gender="male")
    db.session.add(e); db.session.commit(); return e


def _make_allocation(employee_id, bed_id, check_in, check_out=None, status="confirmed"):
    a = Allocation(
        employee_id=employee_id, bed_id=bed_id,
        check_in_date=check_in, check_out_date=check_out, status=status,
    )
    db.session.add(a); db.session.commit(); return a


def _cleanup(*objs):
    for o in objs:
        try: db.session.delete(o)
        except Exception: pass
    try: db.session.commit()
    except Exception: db.session.rollback()


# =========================================================================== #
# TestBuildingOverviewService                                                  #
# =========================================================================== #

class TestBuildingOverviewService:

    def test_returns_list(self, ctx):
        b = _make_building()
        result = svc.building_overview()
        assert isinstance(result, list)
        ids = [r["id"] for r in result]
        assert b.id in ids
        _cleanup(b)

    def test_contains_required_keys(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id)
        _make_bed(r.id)
        result = svc.building_overview()
        item = next(x for x in result if x["id"] == b.id)
        for key in ("total", "available", "occupied", "reserved",
                    "under_maintenance", "occupancy_pct",
                    "floor_count", "room_count"):
            assert key in item, f"missing key: {key}"
        _cleanup(b)

    def test_inactive_filter(self, ctx):
        b_active   = _make_building(active=True)
        b_inactive = _make_building(active=False)
        active_items = svc.building_overview(is_active=True)
        ids = [r["id"] for r in active_items]
        assert b_active.id in ids
        assert b_inactive.id not in ids
        _cleanup(b_active, b_inactive)

    def test_occupancy_pct_zero_when_no_beds(self, ctx):
        b = _make_building()
        result = svc.building_overview()
        item = next(x for x in result if x["id"] == b.id)
        assert item["occupancy_pct"] == 0
        _cleanup(b)

    def test_all_available_when_no_allocations(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=2)
        _make_bed(r.id, "X1")
        _make_bed(r.id, "X2")
        result = svc.building_overview()
        item = next(x for x in result if x["id"] == b.id)
        assert item["available"] == 2
        assert item["occupied"]  == 0
        _cleanup(b)

    def test_date_range_marks_bed_occupied(self, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        r  = _make_room(f.id, capacity=2)
        bd = _make_bed(r.id, "Y1")
        em = _make_employee()
        today = date.today()
        alloc = _make_allocation(em.id, bd.id, today, today + timedelta(days=10))

        result = svc.building_overview(check_in=today, check_out=today + timedelta(days=5))
        item = next(x for x in result if x["id"] == b.id)
        # The bed should count as occupied in the range
        assert item["occupied"] >= 1

        _cleanup(alloc, em, em.user, b)

    def test_bed_outside_range_not_occupied(self, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        r  = _make_room(f.id, capacity=2)
        bd = _make_bed(r.id, "Z1")
        em = _make_employee()
        future = date.today() + timedelta(days=60)
        alloc = _make_allocation(em.id, bd.id, future, future + timedelta(days=5))

        # Query a range BEFORE the allocation
        result = svc.building_overview(
            check_in=date.today(),
            check_out=date.today() + timedelta(days=10),
        )
        item = next(x for x in result if x["id"] == b.id)
        assert item["available"] >= 1

        _cleanup(alloc, em, em.user, b)


# =========================================================================== #
# TestFloorExplorerService                                                     #
# =========================================================================== #

class TestFloorExplorerService:

    def test_returns_building_and_floors(self, ctx):
        b  = _make_building()
        f1 = _make_floor(b.id, 1)
        f2 = _make_floor(b.id, 2)
        data = svc.floor_explorer(b.id)
        assert data["building"]["id"] == b.id
        fids = [f["id"] for f in data["floors"]]
        assert f1.id in fids
        assert f2.id in fids
        _cleanup(b)

    def test_not_found_raises(self, ctx):
        with pytest.raises(ValueError, match="not found"):
            svc.floor_explorer(99999999)

    def test_floor_has_room_count(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        _make_room(f.id)
        _make_room(f.id)
        data  = svc.floor_explorer(b.id)
        floor = next(x for x in data["floors"] if x["id"] == f.id)
        assert floor["room_count"] == 2
        _cleanup(b)

    def test_floor_occupancy_pct(self, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        r  = _make_room(f.id, capacity=2)
        b1 = _make_bed(r.id, "A1")
        b2 = _make_bed(r.id, "A2")
        b2.status = "occupied"; db.session.commit()
        data  = svc.floor_explorer(b.id)
        floor = next(x for x in data["floors"] if x["id"] == f.id)
        assert floor["occupancy_pct"] > 0
        _cleanup(b)


# =========================================================================== #
# TestRoomExplorerService                                                      #
# =========================================================================== #

class TestRoomExplorerService:

    def test_returns_rooms(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id)
        data = svc.room_explorer(f.id)
        assert data["floor"]["id"] == f.id
        rids = [rm["id"] for rm in data["rooms"]]
        assert r.id in rids
        _cleanup(b)

    def test_not_found_raises(self, ctx):
        with pytest.raises(ValueError, match="not found"):
            svc.room_explorer(99999999)

    def test_amenities_parsed_as_list(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id)
        r.amenities = "wifi, ac, locker"
        db.session.commit()
        data = svc.room_explorer(f.id)
        rm   = next(x for x in data["rooms"] if x["id"] == r.id)
        assert isinstance(rm["amenities"], list)
        assert "wifi" in rm["amenities"]
        _cleanup(b)

    def test_room_bed_counts(self, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        r  = _make_room(f.id, capacity=4)
        _make_bed(r.id, "C1", "available")
        _make_bed(r.id, "C2", "occupied")
        data = svc.room_explorer(f.id)
        rm   = next(x for x in data["rooms"] if x["id"] == r.id)
        assert rm["total"] == 2
        assert rm["occupied"] >= 1
        _cleanup(b)


# =========================================================================== #
# TestBedDetailService                                                         #
# =========================================================================== #

class TestBedDetailService:

    def test_returns_room_and_beds(self, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        r  = _make_room(f.id, capacity=2)
        bd = _make_bed(r.id, "D1")
        data = svc.bed_detail(r.id)
        assert data["room"]["id"] == r.id
        bids = [bx["id"] for bx in data["beds"]]
        assert bd.id in bids
        _cleanup(b)

    def test_not_found_raises(self, ctx):
        with pytest.raises(ValueError, match="not found"):
            svc.bed_detail(99999999)

    def test_available_bed_flagged_correctly(self, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        r  = _make_room(f.id, capacity=2)
        bd = _make_bed(r.id, "E1", "available")
        data = svc.bed_detail(r.id)
        bed  = next(x for x in data["beds"] if x["id"] == bd.id)
        assert bed["is_available"] is True
        assert bed["allocation"] is None
        _cleanup(b)

    def test_allocated_bed_not_available(self, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        r  = _make_room(f.id, capacity=2)
        bd = _make_bed(r.id, "F1", "available")
        em = _make_employee()
        today = date.today()
        alloc = _make_allocation(em.id, bd.id, today)
        data = svc.bed_detail(r.id, check_in=today)
        bed  = next(x for x in data["beds"] if x["id"] == bd.id)
        assert bed["is_available"] is False
        assert bed["allocation"] is not None
        assert bed["allocation"]["id"] == alloc.id
        _cleanup(alloc, em, em.user, b)

    def test_summary_returned(self, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        r  = _make_room(f.id, capacity=4)
        _make_bed(r.id, "G1", "available")
        _make_bed(r.id, "G2", "occupied")
        data = svc.bed_detail(r.id)
        s    = data["summary"]
        assert "total" in s
        assert "available" in s
        assert "occupied" in s
        assert "occupancy_pct" in s
        _cleanup(b)

    def test_maintenance_bed_not_available(self, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        r  = _make_room(f.id, capacity=2)
        bd = _make_bed(r.id, "H1", "under_maintenance")
        data = svc.bed_detail(r.id)
        bed  = next(x for x in data["beds"] if x["id"] == bd.id)
        assert bed["is_available"] is False
        _cleanup(b)


# =========================================================================== #
# TestExplorerAPIAccess                                                        #
# =========================================================================== #

class TestExplorerAPIAccess:

    def test_unauthenticated_redirected(self, client):
        r = client.get("/api/explorer/buildings")
        assert r.status_code in (302, 401)

    def test_resident_blocked(self, resident_client):
        r = resident_client.get("/api/explorer/buildings")
        assert r.status_code == 403

    def test_manager_can_access_buildings(self, manager_client):
        r = manager_client.get("/api/explorer/buildings")
        assert r.status_code == 200

    def test_admin_can_access_buildings(self, admin_client):
        r = admin_client.get("/api/explorer/buildings")
        assert r.status_code == 200

    def test_resident_blocked_from_floors(self, resident_client, ctx):
        b = _make_building()
        r = resident_client.get(f"/api/explorer/buildings/{b.id}")
        assert r.status_code == 403
        _cleanup(b)

    def test_resident_blocked_from_rooms(self, resident_client, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = resident_client.get(f"/api/explorer/floors/{f.id}")
        assert r.status_code == 403
        _cleanup(b)

    def test_resident_blocked_from_beds(self, resident_client, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        rm = _make_room(f.id, capacity=1)
        r  = resident_client.get(f"/api/explorer/rooms/{rm.id}")
        assert r.status_code == 403
        _cleanup(b)

    def test_unauthenticated_blocked_from_explorer_page(self, client):
        r = client.get("/explorer")
        assert r.status_code in (302, 401)

    def test_manager_can_access_explorer_page(self, manager_client):
        r = manager_client.get("/explorer")
        assert r.status_code == 200


# =========================================================================== #
# TestExplorerAPIBuildings                                                     #
# =========================================================================== #

class TestExplorerAPIBuildings:

    def test_response_shape(self, manager_client):
        r = manager_client.get("/api/explorer/buildings")
        assert r.status_code == 200
        body = r.get_json()
        assert "buildings" in body
        assert isinstance(body["buildings"], list)

    def test_building_has_expected_fields(self, manager_client, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        rm = _make_room(f.id, capacity=2)
        _make_bed(rm.id)
        r  = manager_client.get("/api/explorer/buildings")
        body = r.get_json()
        item = next((x for x in body["buildings"] if x["id"] == b.id), None)
        assert item is not None
        for key in ("building_name", "total", "available", "occupied",
                    "reserved", "under_maintenance", "occupancy_pct",
                    "floor_count", "room_count"):
            assert key in item
        _cleanup(b)

    def test_is_active_filter(self, manager_client, ctx):
        b_active   = _make_building(active=True)
        b_inactive = _make_building(active=False)
        r = manager_client.get("/api/explorer/buildings?is_active=true")
        ids = [x["id"] for x in r.get_json()["buildings"]]
        assert b_active.id in ids
        assert b_inactive.id not in ids
        _cleanup(b_active, b_inactive)

    def test_date_params_accepted(self, manager_client):
        r = manager_client.get("/api/explorer/buildings?check_in=2025-01-01&check_out=2025-01-31")
        assert r.status_code == 200


# =========================================================================== #
# TestExplorerAPIFloors                                                        #
# =========================================================================== #

class TestExplorerAPIFloors:

    def test_valid_building(self, manager_client, ctx):
        b = _make_building()
        f = _make_floor(b.id, 1)
        r = manager_client.get(f"/api/explorer/buildings/{b.id}")
        assert r.status_code == 200
        body = r.get_json()
        assert body["building"]["id"] == b.id
        fids = [fl["id"] for fl in body["floors"]]
        assert f.id in fids
        _cleanup(b)

    def test_nonexistent_building_404(self, manager_client):
        r = manager_client.get("/api/explorer/buildings/99999999")
        assert r.status_code == 404

    def test_floor_has_occupancy_fields(self, manager_client, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        rm = _make_room(f.id, capacity=2)
        _make_bed(rm.id)
        r  = manager_client.get(f"/api/explorer/buildings/{b.id}")
        floor = next(x for x in r.get_json()["floors"] if x["id"] == f.id)
        for key in ("total", "available", "occupied", "occupancy_pct", "room_count"):
            assert key in floor
        _cleanup(b)

    def test_date_range_accepted(self, manager_client, ctx):
        b = _make_building()
        _make_floor(b.id)
        r = manager_client.get(f"/api/explorer/buildings/{b.id}?check_in=2025-06-01&check_out=2025-06-30")
        assert r.status_code == 200
        _cleanup(b)


# =========================================================================== #
# TestExplorerAPIRooms                                                         #
# =========================================================================== #

class TestExplorerAPIRooms:

    def test_valid_floor(self, manager_client, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        rm = _make_room(f.id, capacity=2)
        r  = manager_client.get(f"/api/explorer/floors/{f.id}")
        assert r.status_code == 200
        body = r.get_json()
        assert body["floor"]["id"] == f.id
        rids = [x["id"] for x in body["rooms"]]
        assert rm.id in rids
        _cleanup(b)

    def test_nonexistent_floor_404(self, manager_client):
        r = manager_client.get("/api/explorer/floors/99999999")
        assert r.status_code == 404

    def test_room_has_amenities_list(self, manager_client, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        rm = _make_room(f.id, capacity=2)
        rm.amenities = "wifi, ac"
        db.session.commit()
        r    = manager_client.get(f"/api/explorer/floors/{f.id}")
        room = next(x for x in r.get_json()["rooms"] if x["id"] == rm.id)
        assert isinstance(room["amenities"], list)
        _cleanup(b)

    def test_room_has_monthly_rent(self, manager_client, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        rm = _make_room(f.id, capacity=2)
        r  = manager_client.get(f"/api/explorer/floors/{f.id}")
        room = next(x for x in r.get_json()["rooms"] if x["id"] == rm.id)
        assert "monthly_rent" in room
        _cleanup(b)


# =========================================================================== #
# TestExplorerAPIBeds                                                          #
# =========================================================================== #

class TestExplorerAPIBeds:

    def test_valid_room(self, manager_client, ctx):
        b   = _make_building()
        f   = _make_floor(b.id)
        rm  = _make_room(f.id, capacity=3)
        bd  = _make_bed(rm.id, "P1")
        r   = manager_client.get(f"/api/explorer/rooms/{rm.id}")
        assert r.status_code == 200
        body = r.get_json()
        assert body["room"]["id"] == rm.id
        bids = [x["id"] for x in body["beds"]]
        assert bd.id in bids
        _cleanup(b)

    def test_nonexistent_room_404(self, manager_client):
        r = manager_client.get("/api/explorer/rooms/99999999")
        assert r.status_code == 404

    def test_bed_has_is_available(self, manager_client, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        rm = _make_room(f.id, capacity=2)
        bd = _make_bed(rm.id, "Q1", "available")
        r  = manager_client.get(f"/api/explorer/rooms/{rm.id}")
        bed = next(x for x in r.get_json()["beds"] if x["id"] == bd.id)
        assert "is_available" in bed
        assert bed["is_available"] is True
        _cleanup(b)

    def test_occupied_bed_not_available(self, manager_client, ctx):
        b   = _make_building()
        f   = _make_floor(b.id)
        rm  = _make_room(f.id, capacity=2)
        bd  = _make_bed(rm.id, "R1", "available")
        em  = _make_employee()
        today = date.today()
        alloc = _make_allocation(em.id, bd.id, today)
        r = manager_client.get(f"/api/explorer/rooms/{rm.id}?check_in={today}")
        bed = next(x for x in r.get_json()["beds"] if x["id"] == bd.id)
        assert bed["is_available"] is False
        _cleanup(alloc, em, em.user, b)

    def test_response_has_summary(self, manager_client, ctx):
        b  = _make_building()
        f  = _make_floor(b.id)
        rm = _make_room(f.id, capacity=2)
        _make_bed(rm.id, "S1")
        r  = manager_client.get(f"/api/explorer/rooms/{rm.id}")
        body = r.get_json()
        assert "summary" in body
        for key in ("total", "available", "occupied", "occupancy_pct"):
            assert key in body["summary"]
        _cleanup(b)

    def test_date_range_outside_allocation_shows_available(self, manager_client, ctx):
        b   = _make_building()
        f   = _make_floor(b.id)
        rm  = _make_room(f.id, capacity=2)
        bd  = _make_bed(rm.id, "T1", "available")
        em  = _make_employee()
        far_future = date.today() + timedelta(days=200)
        alloc = _make_allocation(em.id, bd.id, far_future, far_future + timedelta(days=10))
        # Query a range well before the allocation
        r = manager_client.get(
            f"/api/explorer/rooms/{rm.id}"
            f"?check_in={date.today()}&check_out={date.today() + timedelta(days=5)}"
        )
        bed = next(x for x in r.get_json()["beds"] if x["id"] == bd.id)
        assert bed["is_available"] is True
        _cleanup(alloc, em, em.user, b)


# =========================================================================== #
# TestExplorerHTMLPage                                                         #
# =========================================================================== #

class TestExplorerHTMLPage:

    def test_page_loads(self, manager_client):
        r = manager_client.get("/explorer")
        assert r.status_code == 200

    def test_page_contains_app_root(self, manager_client):
        r = manager_client.get("/explorer")
        assert b"explorer-root" in r.data

    def test_page_contains_api_calls(self, manager_client):
        r = manager_client.get("/explorer")
        assert b"/api/explorer/buildings" in r.data

    def test_page_has_date_toolbar(self, manager_client):
        r = manager_client.get("/explorer")
        assert b"ci-date" in r.data
        assert b"co-date" in r.data

    def test_page_has_legend(self, manager_client):
        r = manager_client.get("/explorer")
        assert b"Available" in r.data
        assert b"Occupied" in r.data
        assert b"Reserved" in r.data
        assert b"Maintenance" in r.data

    def test_page_has_breadcrumb(self, manager_client):
        r = manager_client.get("/explorer")
        assert b"All Buildings" in r.data

    def test_sidebar_link_present(self, manager_client):
        r = manager_client.get("/manager/dashboard")
        assert b"Space Explorer" in r.data

    def test_admin_can_load_page(self, admin_client):
        r = admin_client.get("/explorer")
        assert r.status_code == 200
