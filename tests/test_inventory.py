"""
dwellora — Phase 4 Inventory Management test suite.

Coverage:
  - Building CRUD (create, read, update, deactivate)
  - Building policy CRUD
  - Floor CRUD
  - Room CRUD + amenity / gender / rent configuration
  - Bed CRUD
  - Business rule enforcement:
      * Duplicate building names rejected
      * Duplicate floor numbers within a building rejected
      * Duplicate room numbers within a floor rejected
      * Duplicate bed numbers within a room rejected
      * Bed count exceeding room capacity rejected
      * Inactive building blocks bed creation + allocation-status update
  - REST API access control (admin vs manager vs resident vs unauthenticated)
  - Pagination and filters
  - Inventory summary endpoint

Fixtures:
  ctx         — function-scoped app context
  admin_client / manager_client / resident_client / client — from conftest
"""

import uuid
import pytest

from app.extensions import db
from app.models.building import Building, BuildingPolicy, Floor, Room, Bed
from app.services import inventory_service as svc


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

def uid() -> str:
    return uuid.uuid4().hex[:8]


def _make_building(name: str = None, active: bool = True) -> Building:
    """Create and persist a Building, bypass service for setup speed."""
    b = Building(
        building_name=name or f"Block-{uid()}",
        address="123 Test St",
        gender_policy="mixed",
        is_active=active,
    )
    db.session.add(b)
    db.session.commit()
    return b


def _make_floor(building_id: int, floor_number: int = 1) -> Floor:
    f = Floor(building_id=building_id, floor_number=floor_number, floor_name="Test floor")
    db.session.add(f)
    db.session.commit()
    return f


def _make_room(floor_id: int, room_number: str = None, capacity: int = 4) -> Room:
    r = Room(
        floor_id=floor_id,
        room_number=room_number or f"R{uid()[:4]}",
        room_type="single",
        capacity=capacity,
        gender_eligibility="mixed",
        monthly_rent=1000,
        status="active",
    )
    db.session.add(r)
    db.session.commit()
    return r


def _make_bed(room_id: int, bed_number: str = None) -> Bed:
    b = Bed(room_id=room_id, bed_number=bed_number or f"B{uid()[:4]}", status="available")
    db.session.add(b)
    db.session.commit()
    return b


def _cleanup(*objects):
    for obj in objects:
        try:
            db.session.delete(obj)
        except Exception:
            pass
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()


# =========================================================================== #
# TestBuildingService                                                          #
# =========================================================================== #

class TestBuildingService:

    def test_create_building_success(self, ctx):
        name = f"Alpha-{uid()}"
        result = svc.create_building({"building_name": name, "gender_policy": "male"})
        assert result["building_name"] == name
        assert result["gender_policy"] == "male"
        b = db.session.get(Building, result["id"])
        _cleanup(b)

    def test_create_building_duplicate_name_raises(self, ctx):
        name = f"Dup-{uid()}"
        b = _make_building(name)
        with pytest.raises(ValueError, match="already exists"):
            svc.create_building({"building_name": name})
        _cleanup(b)

    def test_get_building_success(self, ctx):
        b = _make_building()
        result = svc.get_building(b.id)
        assert result["id"] == b.id
        _cleanup(b)

    def test_get_building_not_found_raises(self, ctx):
        with pytest.raises(ValueError, match="not found"):
            svc.get_building(99999999)

    def test_update_building_name(self, ctx):
        b = _make_building()
        new_name = f"Updated-{uid()}"
        result = svc.update_building(b.id, {"building_name": new_name})
        assert result["building_name"] == new_name
        _cleanup(b)

    def test_update_building_name_collision_raises(self, ctx):
        b1 = _make_building()
        b2 = _make_building()
        with pytest.raises(ValueError, match="already exists"):
            svc.update_building(b2.id, {"building_name": b1.building_name})
        _cleanup(b1, b2)

    def test_deactivate_building(self, ctx):
        b = _make_building(active=True)
        result = svc.deactivate_building(b.id)
        assert result["is_active"] is False
        _cleanup(b)

    def test_deactivate_already_inactive_raises(self, ctx):
        b = _make_building(active=False)
        with pytest.raises(ValueError, match="already inactive"):
            svc.deactivate_building(b.id)
        _cleanup(b)

    def test_list_buildings_pagination(self, ctx):
        buildings = [_make_building() for _ in range(3)]
        items, meta = svc.list_buildings(page=1, per_page=2)
        assert meta["per_page"] == 2
        assert meta["total"] >= 3
        for b in buildings:
            _cleanup(b)

    def test_list_buildings_filter_active(self, ctx):
        b_active   = _make_building(active=True)
        b_inactive = _make_building(active=False)
        items, _ = svc.list_buildings(is_active=True)
        ids = [i["id"] for i in items]
        assert b_active.id in ids
        assert b_inactive.id not in ids
        _cleanup(b_active, b_inactive)

    def test_list_buildings_search(self, ctx):
        unique_part = uid()
        b = _make_building(name=f"SearchMe-{unique_part}")
        items, _ = svc.list_buildings(search=unique_part)
        assert any(i["id"] == b.id for i in items)
        _cleanup(b)


# =========================================================================== #
# TestBuildingPolicyService                                                    #
# =========================================================================== #

class TestBuildingPolicyService:

    def test_set_policy_creates(self, ctx):
        b = _make_building()
        result = svc.set_policy(b.id, "max_occupants", "100")
        assert result["policy_key"] == "max_occupants"
        assert result["policy_value"] == "100"
        _cleanup(b)

    def test_set_policy_updates_existing(self, ctx):
        b = _make_building()
        svc.set_policy(b.id, "guest_allowed", "false")
        updated = svc.set_policy(b.id, "guest_allowed", "true")
        assert updated["policy_value"] == "true"
        _cleanup(b)

    def test_list_policies(self, ctx):
        b = _make_building()
        svc.set_policy(b.id, "key_one", "v1")
        svc.set_policy(b.id, "key_two", "v2")
        policies = svc.list_policies(b.id)
        keys = {p["policy_key"] for p in policies}
        assert "key_one" in keys
        assert "key_two" in keys
        _cleanup(b)

    def test_delete_policy(self, ctx):
        b = _make_building()
        p_dict = svc.set_policy(b.id, "deleteme", "yes")
        svc.delete_policy(b.id, p_dict["id"])
        remaining = svc.list_policies(b.id)
        assert all(p["policy_key"] != "deleteme" for p in remaining)
        _cleanup(b)

    def test_delete_policy_not_found_raises(self, ctx):
        b = _make_building()
        with pytest.raises(ValueError, match="not found"):
            svc.delete_policy(b.id, 99999999)
        _cleanup(b)

    def test_set_policy_on_nonexistent_building_raises(self, ctx):
        with pytest.raises(ValueError, match="not found"):
            svc.set_policy(99999999, "some_key", "val")


# =========================================================================== #
# TestFloorService                                                             #
# =========================================================================== #

class TestFloorService:

    def test_create_floor_success(self, ctx):
        b = _make_building()
        result = svc.create_floor(b.id, {"floor_number": 1, "floor_name": "Ground"})
        assert result["floor_number"] == 1
        assert result["building_id"] == b.id
        _cleanup(b)

    def test_duplicate_floor_number_raises(self, ctx):
        b = _make_building()
        svc.create_floor(b.id, {"floor_number": 2})
        with pytest.raises(ValueError, match="already exists"):
            svc.create_floor(b.id, {"floor_number": 2})
        _cleanup(b)

    def test_same_floor_number_different_building_allowed(self, ctx):
        b1 = _make_building()
        b2 = _make_building()
        f1 = svc.create_floor(b1.id, {"floor_number": 1})
        f2 = svc.create_floor(b2.id, {"floor_number": 1})
        assert f1["id"] != f2["id"]
        _cleanup(b1, b2)

    def test_update_floor_name(self, ctx):
        b = _make_building()
        f = svc.create_floor(b.id, {"floor_number": 1})
        updated = svc.update_floor(b.id, f["id"], {"floor_name": "Mezzanine"})
        assert updated["floor_name"] == "Mezzanine"
        _cleanup(b)

    def test_list_floors(self, ctx):
        b = _make_building()
        svc.create_floor(b.id, {"floor_number": 1})
        svc.create_floor(b.id, {"floor_number": 2})
        floors = svc.list_floors(b.id)
        assert len(floors) == 2
        _cleanup(b)

    def test_get_floor_wrong_building_raises(self, ctx):
        b1 = _make_building()
        b2 = _make_building()
        f = _make_floor(b1.id)
        with pytest.raises(ValueError):
            svc.get_floor(b2.id, f.id)
        _cleanup(b1, b2)


# =========================================================================== #
# TestRoomService                                                              #
# =========================================================================== #

class TestRoomService:

    def test_create_room_success(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        result = svc.create_room(f.id, {
            "room_number": "101",
            "room_type": "single",
            "capacity": 2,
            "monthly_rent": "1200.00",
            "gender_eligibility": "mixed",
            "status": "active",
        })
        assert result["room_number"] == "101"
        assert result["floor_id"] == f.id
        _cleanup(b)

    def test_duplicate_room_number_on_same_floor_raises(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        svc.create_room(f.id, {"room_number": "101", "capacity": 1, "monthly_rent": 0})
        with pytest.raises(ValueError, match="already exists"):
            svc.create_room(f.id, {"room_number": "101", "capacity": 1, "monthly_rent": 0})
        _cleanup(b)

    def test_same_room_number_different_floor_allowed(self, ctx):
        b = _make_building()
        f1 = _make_floor(b.id, 1)
        f2 = _make_floor(b.id, 2)
        r1 = svc.create_room(f1.id, {"room_number": "101", "capacity": 1, "monthly_rent": 0})
        r2 = svc.create_room(f2.id, {"room_number": "101", "capacity": 1, "monthly_rent": 0})
        assert r1["id"] != r2["id"]
        _cleanup(b)

    def test_update_room_number(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = svc.create_room(f.id, {"room_number": "201", "capacity": 1, "monthly_rent": 0})
        updated = svc.update_room(r["id"], {"room_number": "202"})
        assert updated["room_number"] == "202"
        _cleanup(b)

    def test_reduce_capacity_below_bed_count_raises(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=3)
        _make_bed(r.id)
        _make_bed(r.id)
        with pytest.raises(ValueError, match="capacity"):
            svc.update_room(r.id, {"capacity": 1})
        _cleanup(b)

    def test_configure_amenities(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id)
        result = svc.configure_room_amenities(r.id, "wifi, ac, locker")
        assert result["amenities"] == "wifi, ac, locker"
        _cleanup(b)

    def test_configure_gender_eligibility(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id)
        result = svc.configure_room_gender(r.id, "male")
        assert result["gender_eligibility"] == "male"
        _cleanup(b)

    def test_configure_gender_invalid_raises(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id)
        with pytest.raises(ValueError):
            svc.configure_room_gender(r.id, "nonbinary")
        _cleanup(b)

    def test_configure_rent(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id)
        result = svc.configure_room_rent(r.id, 1500.0)
        assert float(result["monthly_rent"]) == 1500.0
        _cleanup(b)

    def test_configure_negative_rent_raises(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id)
        with pytest.raises(ValueError, match="negative"):
            svc.configure_room_rent(r.id, -100)
        _cleanup(b)

    def test_list_rooms_filter_by_building(self, ctx):
        b1 = _make_building()
        b2 = _make_building()
        f1 = _make_floor(b1.id)
        f2 = _make_floor(b2.id)
        r1 = _make_room(f1.id)
        r2 = _make_room(f2.id)
        items, _ = svc.list_rooms(building_id=b1.id)
        ids = [i["id"] for i in items]
        assert r1.id in ids
        assert r2.id not in ids
        _cleanup(b1, b2)

    def test_list_rooms_filter_by_status(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r_active = _make_room(f.id)
        r_maintenance = _make_room(f.id)
        r_maintenance.status = "maintenance"
        db.session.commit()
        items, _ = svc.list_rooms(floor_id=f.id, status="maintenance")
        ids = [i["id"] for i in items]
        assert r_maintenance.id in ids
        assert r_active.id not in ids
        _cleanup(b)

    def test_list_rooms_pagination(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        for i in range(5):
            _make_room(f.id)
        items, meta = svc.list_rooms(floor_id=f.id, page=1, per_page=2)
        assert len(items) == 2
        assert meta["total"] >= 5
        _cleanup(b)


# =========================================================================== #
# TestBedService                                                               #
# =========================================================================== #

class TestBedService:

    def test_create_bed_success(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=4)
        result = svc.create_bed(r.id, {"bed_number": "A1"})
        assert result["bed_number"] == "A1"
        assert result["room_id"] == r.id
        _cleanup(b)

    def test_duplicate_bed_number_in_room_raises(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=4)
        svc.create_bed(r.id, {"bed_number": "A1"})
        with pytest.raises(ValueError, match="already exists"):
            svc.create_bed(r.id, {"bed_number": "A1"})
        _cleanup(b)

    def test_same_bed_number_different_room_allowed(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r1 = _make_room(f.id, capacity=2)
        r2 = _make_room(f.id, capacity=2)
        bed1 = svc.create_bed(r1.id, {"bed_number": "A1"})
        bed2 = svc.create_bed(r2.id, {"bed_number": "A1"})
        assert bed1["id"] != bed2["id"]
        _cleanup(b)

    def test_capacity_exceeded_raises(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=1)
        svc.create_bed(r.id, {"bed_number": "A1"})
        with pytest.raises(ValueError, match="capacity"):
            svc.create_bed(r.id, {"bed_number": "A2"})
        _cleanup(b)

    def test_inactive_building_blocks_bed_creation(self, ctx):
        b = _make_building(active=False)
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=4)
        with pytest.raises(ValueError, match="inactive"):
            svc.create_bed(r.id, {"bed_number": "X1"})
        _cleanup(b)

    def test_inactive_building_blocks_bed_status_to_available(self, ctx):
        # Create in an active building, deactivate, then try to set available
        b = _make_building(active=True)
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=2)
        bed = _make_bed(r.id)
        b.is_active = False
        db.session.commit()
        with pytest.raises(ValueError, match="inactive"):
            svc.update_bed(bed.id, {"status": "available"})
        _cleanup(b)

    def test_update_bed_status(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=2)
        bed = _make_bed(r.id)
        result = svc.update_bed(bed.id, {"status": "occupied"})
        assert result["status"] == "occupied"
        _cleanup(b)

    def test_update_bed_number(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=2)
        bed = _make_bed(r.id)
        result = svc.update_bed(bed.id, {"bed_number": "Z99"})
        assert result["bed_number"] == "Z99"
        _cleanup(b)

    def test_update_bed_number_collision_raises(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=4)
        bed1 = _make_bed(r.id, "B1")
        bed2 = _make_bed(r.id, "B2")
        with pytest.raises(ValueError, match="already exists"):
            svc.update_bed(bed2.id, {"bed_number": "B1"})
        _cleanup(b)

    def test_list_beds(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=4)
        _make_bed(r.id, "C1")
        _make_bed(r.id, "C2")
        beds = svc.list_beds(r.id)
        assert len(beds) == 2
        _cleanup(b)

    def test_list_beds_filter_by_status(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=4)
        bed_avail = _make_bed(r.id, "D1")
        bed_occ   = _make_bed(r.id, "D2")
        bed_occ.status = "occupied"
        db.session.commit()
        beds = svc.list_beds(r.id, status="available")
        ids = [bd["id"] for bd in beds]
        assert bed_avail.id in ids
        assert bed_occ.id not in ids
        _cleanup(b)

    def test_get_bed_not_found_raises(self, ctx):
        with pytest.raises(ValueError, match="not found"):
            svc.get_bed(99999999)


# =========================================================================== #
# TestInventorySummary                                                         #
# =========================================================================== #

class TestInventorySummary:

    def test_summary_global(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=2)
        _make_bed(r.id, "S1")
        summary = svc.get_inventory_summary()
        assert summary["buildings"] >= 1
        assert summary["floors"] >= 1
        assert summary["rooms"] >= 1
        assert summary["beds"] >= 1
        _cleanup(b)

    def test_summary_scoped_to_building(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=2)
        _make_bed(r.id, "T1")
        summary = svc.get_inventory_summary(building_id=b.id)
        assert summary["buildings"] == 1
        assert summary["floors"] == 1
        assert summary["rooms"] == 1
        assert summary["beds"] == 1
        _cleanup(b)

    def test_summary_bed_status_breakdown(self, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r = _make_room(f.id, capacity=4)
        bed1 = _make_bed(r.id, "E1")
        bed2 = _make_bed(r.id, "E2")
        bed2.status = "occupied"
        db.session.commit()
        summary = svc.get_inventory_summary(building_id=b.id)
        assert summary["beds_by_status"]["available"] >= 1
        assert summary["beds_by_status"]["occupied"] >= 1
        _cleanup(b)


# =========================================================================== #
# TestInventoryAPI (REST endpoints)                                            #
# =========================================================================== #

class TestInventoryAPIAccess:
    """RBAC: who can reach which endpoints."""

    def test_unauthenticated_blocked_buildings(self, client):
        r = client.get("/api/inventory/buildings")
        assert r.status_code in (302, 401)

    def test_manager_can_list_buildings(self, manager_client):
        r = manager_client.get("/api/inventory/buildings")
        assert r.status_code == 200

    def test_resident_blocked_from_buildings(self, resident_client):
        r = resident_client.get("/api/inventory/buildings")
        assert r.status_code == 403

    def test_manager_cannot_create_building(self, manager_client):
        r = manager_client.post(
            "/api/inventory/buildings",
            json={"building_name": f"Mgr-{uid()}", "gender_policy": "mixed"},
        )
        assert r.status_code == 403

    def test_admin_can_create_building(self, admin_client):
        r = admin_client.post(
            "/api/inventory/buildings",
            json={"building_name": f"API-{uid()}", "gender_policy": "mixed"},
            content_type="application/json",
        )
        assert r.status_code == 201
        # Cleanup
        data = r.get_json()
        bid = data.get("id")
        if bid:
            with admin_client.application.app_context():
                b = db.session.get(Building, bid)
                if b:
                    db.session.delete(b)
                    db.session.commit()

    def test_manager_can_list_rooms(self, manager_client):
        r = manager_client.get("/api/inventory/rooms")
        assert r.status_code == 200

    def test_manager_can_view_summary(self, manager_client):
        r = manager_client.get("/api/inventory/summary")
        assert r.status_code == 200

    def test_resident_blocked_from_summary(self, resident_client):
        r = resident_client.get("/api/inventory/summary")
        assert r.status_code == 403


class TestInventoryAPIBuildings:
    """Full CRUD flow over HTTP for buildings."""

    def _create(self, admin_client, name: str = None) -> dict:
        r = admin_client.post(
            "/api/inventory/buildings",
            json={"building_name": name or f"HTTP-{uid()}", "gender_policy": "mixed"},
            content_type="application/json",
        )
        assert r.status_code == 201
        return r.get_json()

    def _delete(self, admin_client, bid: int) -> None:
        with admin_client.application.app_context():
            b = db.session.get(Building, bid)
            if b:
                db.session.delete(b)
                db.session.commit()

    def test_create_and_get(self, admin_client):
        data = self._create(admin_client)
        bid  = data["id"]
        r = admin_client.get(f"/api/inventory/buildings/{bid}")
        assert r.status_code == 200
        assert r.get_json()["id"] == bid
        self._delete(admin_client, bid)

    def test_list_buildings_returns_meta(self, admin_client):
        r = admin_client.get("/api/inventory/buildings?page=1&per_page=5")
        assert r.status_code == 200
        body = r.get_json()
        assert "buildings" in body
        assert "meta" in body
        assert "total" in body["meta"]

    def test_patch_building(self, admin_client):
        data = self._create(admin_client)
        bid  = data["id"]
        r = admin_client.patch(
            f"/api/inventory/buildings/{bid}",
            json={"description": "Updated desc"},
            content_type="application/json",
        )
        assert r.status_code == 200
        assert r.get_json()["description"] == "Updated desc"
        self._delete(admin_client, bid)

    def test_deactivate_building(self, admin_client):
        data = self._create(admin_client)
        bid  = data["id"]
        r = admin_client.post(f"/api/inventory/buildings/{bid}/deactivate")
        assert r.status_code == 200
        assert r.get_json()["is_active"] is False
        self._delete(admin_client, bid)

    def test_get_nonexistent_building_404(self, admin_client):
        r = admin_client.get("/api/inventory/buildings/99999999")
        assert r.status_code == 404

    def test_duplicate_name_409(self, admin_client):
        name = f"DupHTTP-{uid()}"
        d1 = self._create(admin_client, name)
        r  = admin_client.post(
            "/api/inventory/buildings",
            json={"building_name": name, "gender_policy": "mixed"},
            content_type="application/json",
        )
        assert r.status_code == 409
        self._delete(admin_client, d1["id"])

    def test_validation_error_422(self, admin_client):
        r = admin_client.post(
            "/api/inventory/buildings",
            json={"building_name": "X", "gender_policy": "INVALID_POLICY"},
            content_type="application/json",
        )
        assert r.status_code == 422


class TestInventoryAPIFloors:

    def _setup(self, admin_client) -> int:
        """Create a building and return its id."""
        r = admin_client.post(
            "/api/inventory/buildings",
            json={"building_name": f"FlrHTTP-{uid()}"},
            content_type="application/json",
        )
        return r.get_json()["id"]

    def _teardown(self, admin_client, bid: int) -> None:
        with admin_client.application.app_context():
            b = db.session.get(Building, bid)
            if b:
                db.session.delete(b)
                db.session.commit()

    def test_create_floor(self, admin_client):
        bid = self._setup(admin_client)
        r = admin_client.post(
            f"/api/inventory/buildings/{bid}/floors",
            json={"floor_number": 1, "floor_name": "Ground"},
            content_type="application/json",
        )
        assert r.status_code == 201
        self._teardown(admin_client, bid)

    def test_list_floors(self, admin_client):
        bid = self._setup(admin_client)
        admin_client.post(
            f"/api/inventory/buildings/{bid}/floors",
            json={"floor_number": 1},
            content_type="application/json",
        )
        r = admin_client.get(f"/api/inventory/buildings/{bid}/floors")
        assert r.status_code == 200
        assert len(r.get_json()["floors"]) == 1
        self._teardown(admin_client, bid)

    def test_duplicate_floor_409(self, admin_client):
        bid = self._setup(admin_client)
        admin_client.post(
            f"/api/inventory/buildings/{bid}/floors",
            json={"floor_number": 2},
            content_type="application/json",
        )
        r = admin_client.post(
            f"/api/inventory/buildings/{bid}/floors",
            json={"floor_number": 2},
            content_type="application/json",
        )
        assert r.status_code == 409
        self._teardown(admin_client, bid)


class TestInventoryAPIRooms:

    def _setup(self, admin_client):
        """Return (building_id, floor_id)."""
        r_b = admin_client.post(
            "/api/inventory/buildings",
            json={"building_name": f"RmHTTP-{uid()}"},
            content_type="application/json",
        )
        bid = r_b.get_json()["id"]
        r_f = admin_client.post(
            f"/api/inventory/buildings/{bid}/floors",
            json={"floor_number": 1},
            content_type="application/json",
        )
        fid = r_f.get_json()["id"]
        return bid, fid

    def _teardown(self, admin_client, bid: int) -> None:
        with admin_client.application.app_context():
            b = db.session.get(Building, bid)
            if b:
                db.session.delete(b)
                db.session.commit()

    def test_create_room(self, admin_client):
        bid, fid = self._setup(admin_client)
        r = admin_client.post(
            f"/api/inventory/buildings/{bid}/floors/{fid}/rooms",
            json={"room_number": "101", "capacity": 2, "monthly_rent": 800},
            content_type="application/json",
        )
        assert r.status_code == 201
        self._teardown(admin_client, bid)

    def test_room_list_with_filter(self, admin_client):
        bid, fid = self._setup(admin_client)
        admin_client.post(
            f"/api/inventory/buildings/{bid}/floors/{fid}/rooms",
            json={"room_number": "201", "capacity": 1, "monthly_rent": 0, "room_type": "single"},
            content_type="application/json",
        )
        r = admin_client.get(f"/api/inventory/rooms?building_id={bid}&room_type=single")
        assert r.status_code == 200
        body = r.get_json()
        assert "rooms" in body
        self._teardown(admin_client, bid)

    def test_configure_amenities_endpoint(self, admin_client):
        bid, fid = self._setup(admin_client)
        r_rm = admin_client.post(
            f"/api/inventory/buildings/{bid}/floors/{fid}/rooms",
            json={"room_number": "301", "capacity": 2, "monthly_rent": 0},
            content_type="application/json",
        )
        rid = r_rm.get_json()["id"]
        r = admin_client.put(
            f"/api/inventory/rooms/{rid}/amenities",
            json={"amenities": "wifi, ac"},
            content_type="application/json",
        )
        assert r.status_code == 200
        assert r.get_json()["amenities"] == "wifi, ac"
        self._teardown(admin_client, bid)

    def test_configure_rent_endpoint(self, admin_client):
        bid, fid = self._setup(admin_client)
        r_rm = admin_client.post(
            f"/api/inventory/buildings/{bid}/floors/{fid}/rooms",
            json={"room_number": "401", "capacity": 2, "monthly_rent": 0},
            content_type="application/json",
        )
        rid = r_rm.get_json()["id"]
        r = admin_client.put(
            f"/api/inventory/rooms/{rid}/rent",
            json={"monthly_rent": 2000},
            content_type="application/json",
        )
        assert r.status_code == 200
        assert float(r.get_json()["monthly_rent"]) == 2000.0
        self._teardown(admin_client, bid)


class TestInventoryAPIBeds:

    def _setup(self, admin_client):
        """Return (building_id, floor_id, room_id)."""
        r_b = admin_client.post(
            "/api/inventory/buildings",
            json={"building_name": f"BedHTTP-{uid()}"},
            content_type="application/json",
        )
        bid = r_b.get_json()["id"]
        r_f = admin_client.post(
            f"/api/inventory/buildings/{bid}/floors",
            json={"floor_number": 1},
            content_type="application/json",
        )
        fid = r_f.get_json()["id"]
        r_r = admin_client.post(
            f"/api/inventory/buildings/{bid}/floors/{fid}/rooms",
            json={"room_number": "501", "capacity": 3, "monthly_rent": 0},
            content_type="application/json",
        )
        rid = r_r.get_json()["id"]
        return bid, fid, rid

    def _teardown(self, admin_client, bid: int) -> None:
        with admin_client.application.app_context():
            b = db.session.get(Building, bid)
            if b:
                db.session.delete(b)
                db.session.commit()

    def test_create_bed(self, admin_client):
        bid, fid, rid = self._setup(admin_client)
        r = admin_client.post(
            f"/api/inventory/rooms/{rid}/beds",
            json={"bed_number": "A1"},
            content_type="application/json",
        )
        assert r.status_code == 201
        self._teardown(admin_client, bid)

    def test_list_beds(self, admin_client):
        bid, fid, rid = self._setup(admin_client)
        admin_client.post(
            f"/api/inventory/rooms/{rid}/beds",
            json={"bed_number": "A1"},
            content_type="application/json",
        )
        admin_client.post(
            f"/api/inventory/rooms/{rid}/beds",
            json={"bed_number": "A2"},
            content_type="application/json",
        )
        r = admin_client.get(f"/api/inventory/rooms/{rid}/beds")
        assert r.status_code == 200
        assert len(r.get_json()["beds"]) == 2
        self._teardown(admin_client, bid)

    def test_capacity_exceeded_400(self, admin_client):
        bid, fid, rid = self._setup(admin_client)
        for i in range(3):
            admin_client.post(
                f"/api/inventory/rooms/{rid}/beds",
                json={"bed_number": f"X{i}"},
                content_type="application/json",
            )
        r = admin_client.post(
            f"/api/inventory/rooms/{rid}/beds",
            json={"bed_number": "X99"},
            content_type="application/json",
        )
        assert r.status_code == 400
        self._teardown(admin_client, bid)

    def test_patch_bed_status(self, admin_client):
        bid, fid, rid = self._setup(admin_client)
        r_b = admin_client.post(
            f"/api/inventory/rooms/{rid}/beds",
            json={"bed_number": "P1"},
            content_type="application/json",
        )
        bed_id = r_b.get_json()["id"]
        r = admin_client.patch(
            f"/api/inventory/beds/{bed_id}",
            json={"status": "occupied"},
            content_type="application/json",
        )
        assert r.status_code == 200
        assert r.get_json()["status"] == "occupied"
        self._teardown(admin_client, bid)

    def test_get_bed_404(self, admin_client):
        r = admin_client.get("/api/inventory/beds/99999999")
        assert r.status_code == 404


class TestInventoryAPISummary:

    def test_summary_endpoint(self, manager_client):
        r = manager_client.get("/api/inventory/summary")
        assert r.status_code == 200
        body = r.get_json()
        assert "buildings" in body
        assert "beds" in body
        assert "beds_by_status" in body

    def test_summary_scoped_by_building(self, admin_client, ctx):
        b = _make_building()
        f = _make_floor(b.id)
        r_obj = _make_room(f.id, capacity=2)
        _make_bed(r_obj.id)

        r = admin_client.get(f"/api/inventory/summary?building_id={b.id}")
        assert r.status_code == 200
        body = r.get_json()
        assert body["buildings"] == 1
        _cleanup(b)
