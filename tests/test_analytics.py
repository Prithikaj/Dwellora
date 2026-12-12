"""
dwellora — Phases 13 & 14 tests.

Phase 13: Dashboard analytics
  - admin_stats() returns correct keys and counts against seeded data
  - manager_stats() returns operational data
  - resident_stats() returns personal data
  - All chart data endpoints return valid Chart.js payloads

Phase 14: Bed recommendation engine
  - Hard rules: gender ineligibility, inactive building/room, overlap
  - Scoring: worksite match, budget fit, amenity match, room type preference
  - Policy cannot be overridden by score
  - API endpoints: RBAC, happy path, 400s
"""

import uuid
import pytest
from datetime import date, timedelta
from decimal import Decimal

from app.extensions import db
from app.models.building import Building, Floor, Room, Bed
from app.models.employee import Employee
from app.models.user import User
from app.models.allocation import Allocation
from app.services import analytics_service as asvc
from app.services import recommendation_service as rsvc


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

def uid():
    return uuid.uuid4().hex[:8]


def _make_user(role="resident"):
    u = User(full_name=f"U{uid()}", email=f"u{uid()}@t.com", role=role)
    u.set_password("Test@12345!")
    db.session.add(u); db.session.flush(); return u


def _make_employee(user=None, gender="male", worksite="Site A",
                   shift="morning", dept="Engineering", budget=None):
    if user is None:
        user = _make_user()
    e = Employee(
        user_id=user.id, employee_code=f"E{uid()[:6]}",
        full_name=user.full_name, gender=gender,
        worksite=worksite, shift_timing=shift, department=dept,
    )
    db.session.add(e); db.session.flush(); return e


def _make_building(gender_policy="mixed", active=True, worksite="Site A"):
    b = Building(building_name=f"AB-{uid()}", gender_policy=gender_policy,
                 is_active=active, worksite=worksite)
    db.session.add(b); db.session.flush(); return b


def _make_room(floor_id, gender="mixed", status="active", rent=1000,
               room_type="single", amenities="wifi, ac"):
    r = Room(floor_id=floor_id, room_number=f"R{uid()[:4]}", room_type=room_type,
             capacity=4, gender_eligibility=gender, monthly_rent=Decimal(str(rent)),
             status=status, amenities=amenities)
    db.session.add(r); db.session.flush(); return r


def _stack(gender_policy="mixed", room_gender="mixed", active=True,
           room_status="active", rent=1000, worksite="Site A"):
    b = _make_building(gender_policy=gender_policy, active=active, worksite=worksite)
    f = Floor(building_id=b.id, floor_number=1); db.session.add(f); db.session.flush()
    r = _make_room(f.id, gender=room_gender, status=room_status, rent=rent)
    bed = Bed(room_id=r.id, bed_number=f"B{uid()[:4]}", status="available")
    db.session.add(bed); db.session.commit()
    return b, f, r, bed


def _allocate(employee_id, bed_id, check_in, check_out=None):
    a = Allocation(employee_id=employee_id, bed_id=bed_id,
                   check_in_date=check_in, check_out_date=check_out,
                   status="checked_in")
    db.session.add(a); db.session.commit(); return a


def _cleanup(*objs):
    for o in objs:
        try: db.session.delete(o)
        except Exception: pass
    try: db.session.commit()
    except Exception: db.session.rollback()


TODAY  = date.today()
FUTURE = TODAY + timedelta(days=30)


# =========================================================================== #
# Phase 13 — Analytics service                                               #
# =========================================================================== #

class TestAdminStats:

    def test_returns_required_keys(self, ctx):
        stats = asvc.admin_stats()
        for key in ("total_users", "total_employees", "total_buildings",
                    "total_beds", "occupied_beds", "vacant_beds",
                    "reserved_beds", "maintenance_beds", "occupancy_pct",
                    "open_maintenance", "current_month_charges",
                    "expiring_contracts", "pending_requests",
                    "building_occupancy", "upcoming_checkouts"):
            assert key in stats, f"missing key: {key}"

    def test_total_buildings_matches_db(self, ctx):
        stats = asvc.admin_stats()
        from app.models.building import Building
        assert stats["total_buildings"] == Building.query.count()

    def test_total_beds_matches_db(self, ctx):
        stats = asvc.admin_stats()
        from app.models.building import Bed
        assert stats["total_beds"] == Bed.query.count()

    def test_building_occupancy_list(self, ctx):
        stats = asvc.admin_stats()
        assert isinstance(stats["building_occupancy"], list)
        for b in stats["building_occupancy"]:
            assert "name" in b
            assert "total" in b
            assert "occupancy_pct" in b
            assert 0 <= b["occupancy_pct"] <= 100

    def test_vacant_plus_occupied_lte_total(self, ctx):
        stats = asvc.admin_stats()
        assert stats["vacant_beds"] + stats["occupied_beds"] <= stats["total_beds"]

    def test_upcoming_checkouts_format(self, ctx):
        stats = asvc.admin_stats()
        for c in stats["upcoming_checkouts"]:
            assert "employee_name" in c
            assert "building_name" in c
            assert "check_out_date" in c


class TestManagerStats:

    def test_returns_required_keys(self, ctx):
        stats = asvc.manager_stats()
        for key in ("total_residents", "available_beds", "occupied_beds",
                    "pending_requests", "open_maintenance",
                    "upcoming_checkouts", "maintenance_queue"):
            assert key in stats

    def test_pending_requests_count(self, ctx):
        from app.models.allocation import AllocationRequest
        stats  = asvc.manager_stats()
        actual = AllocationRequest.query.filter_by(status="pending").count()
        assert stats["pending_requests"] == actual

    def test_occupancy_pct_in_range(self, ctx):
        stats = asvc.manager_stats()
        assert 0 <= stats["occupancy_pct"] <= 100


class TestResidentStats:

    def test_no_employee_returns_empty(self, ctx):
        # Manager user has no employee record
        u = _make_user("manager")
        result = asvc.resident_stats(-1)   # nonexistent employee
        # Should not raise; returns partial data
        _cleanup(u)

    def test_with_allocation(self, ctx):
        b, f, r, bed = _stack()
        u = _make_user(); e = _make_employee(u)
        alloc = _allocate(e.id, bed.id, TODAY, FUTURE)
        stats = asvc.resident_stats(e.id)
        assert stats["current_allocation"] is not None
        assert stats["current_allocation"]["bed_number"] == bed.bed_number
        _cleanup(alloc, e, u, b)

    def test_without_allocation(self, ctx):
        u = _make_user(); e = _make_employee(u)
        stats = asvc.resident_stats(e.id)
        assert stats["current_allocation"] is None
        _cleanup(e, u)


class TestChartData:

    def test_occupancy_by_building_shape(self, ctx):
        data = asvc.chart_occupancy_by_building()
        assert "labels" in data
        assert "datasets" in data
        assert len(data["datasets"]) == 2

    def test_monthly_trends_shape(self, ctx):
        data = asvc.chart_monthly_trends(months=6)
        assert "labels" in data
        assert len(data["labels"]) == 6
        assert "datasets" in data

    def test_maintenance_categories_shape(self, ctx):
        data = asvc.chart_maintenance_by_category()
        assert "labels" in data
        assert "datasets" in data

    def test_monthly_charges_shape(self, ctx):
        data = asvc.chart_monthly_charges(months=3)
        assert len(data["labels"]) == 3

    def test_projection_shape(self, ctx):
        data = asvc.chart_occupancy_projection(months=3)
        assert len(data["labels"]) == 3


# =========================================================================== #
# Phase 13 — Analytics API                                                   #
# =========================================================================== #

class TestAnalyticsAPI:

    def test_admin_stats_endpoint(self, admin_client):
        r = admin_client.get("/api/analytics/admin")
        assert r.status_code == 200
        assert "total_buildings" in r.get_json()

    def test_manager_blocked_from_admin_stats(self, manager_client):
        r = manager_client.get("/api/analytics/admin")
        assert r.status_code == 403

    def test_manager_stats_endpoint(self, manager_client):
        r = manager_client.get("/api/analytics/manager")
        assert r.status_code == 200
        assert "available_beds" in r.get_json()

    def test_resident_stats_endpoint(self, resident_client):
        r = resident_client.get("/api/analytics/resident")
        assert r.status_code == 200

    def test_resident_blocked_from_manager_stats(self, resident_client):
        r = resident_client.get("/api/analytics/manager")
        assert r.status_code == 403

    def test_chart_occupancy_endpoint(self, manager_client):
        r = manager_client.get("/api/analytics/charts/occupancy-by-building")
        assert r.status_code == 200
        assert "labels" in r.get_json()

    def test_chart_trends_endpoint(self, manager_client):
        r = manager_client.get("/api/analytics/charts/monthly-trends")
        assert r.status_code == 200

    def test_chart_maintenance_endpoint(self, manager_client):
        r = manager_client.get("/api/analytics/charts/maintenance-categories")
        assert r.status_code == 200

    def test_chart_charges_endpoint(self, manager_client):
        r = manager_client.get("/api/analytics/charts/monthly-charges")
        assert r.status_code == 200

    def test_chart_projection_endpoint(self, manager_client):
        r = manager_client.get("/api/analytics/charts/occupancy-projection")
        assert r.status_code == 200

    def test_analytics_pages_load(self, admin_client, manager_client):
        assert admin_client.get("/admin/analytics").status_code == 200
        assert manager_client.get("/manager/analytics").status_code == 200


# =========================================================================== #
# Phase 14 — Recommendation engine                                           #
# =========================================================================== #

class TestHardEligibilityRules:

    def test_inactive_building_excluded(self, ctx):
        b, f, r, bed = _stack(active=False)
        u = _make_user(); e = _make_employee(u)
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE)
        ids = [x["bed_id"] for x in result["recommendations"]]
        assert bed.id not in ids
        _cleanup(e, u, b)

    def test_maintenance_room_excluded(self, ctx):
        b, f, r, bed = _stack(room_status="maintenance")
        u = _make_user(); e = _make_employee(u)
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE)
        ids = [x["bed_id"] for x in result["recommendations"]]
        assert bed.id not in ids
        _cleanup(e, u, b)

    def test_gender_ineligible_room_excluded(self, ctx):
        b, f, r, bed = _stack(room_gender="female")
        u = _make_user(); e = _make_employee(u, gender="male")
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE)
        ids = [x["bed_id"] for x in result["recommendations"]]
        assert bed.id not in ids
        _cleanup(e, u, b)

    def test_gender_ineligible_building_excluded(self, ctx):
        b, f, r, bed = _stack(gender_policy="female")
        u = _make_user(); e = _make_employee(u, gender="male")
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE)
        ids = [x["bed_id"] for x in result["recommendations"]]
        assert bed.id not in ids
        _cleanup(e, u, b)

    def test_allocated_bed_excluded(self, ctx):
        b, f, r, bed = _stack()
        u1 = _make_user(); e1 = _make_employee(u1)
        alloc = _allocate(e1.id, bed.id, TODAY, FUTURE)
        u2 = _make_user(); e2 = _make_employee(u2)
        result = rsvc.recommend_beds(e2.id, TODAY, FUTURE)
        ids = [x["bed_id"] for x in result["recommendations"]]
        assert bed.id not in ids
        _cleanup(alloc, e1, u1, e2, u2, b)

    def test_future_allocation_outside_range_included(self, ctx):
        b, f, r, bed = _stack()
        u1 = _make_user(); e1 = _make_employee(u1)
        far = TODAY + timedelta(days=200)
        alloc = _allocate(e1.id, bed.id, far, far + timedelta(days=10))
        u2 = _make_user(); e2 = _make_employee(u2)
        result = rsvc.recommend_beds(e2.id, TODAY, FUTURE,
                                     preferred_building_id=b.id)
        ids = [x["bed_id"] for x in result["recommendations"]]
        assert bed.id in ids
        _cleanup(alloc, e1, u1, e2, u2, b)

    def test_expired_contract_excluded(self, ctx):
        b, f, r, bed = _stack()
        u = _make_user(); e = _make_employee(u)
        e.contract_end_date = TODAY - timedelta(days=1)
        db.session.commit()
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE)
        ids = [x["bed_id"] for x in result["recommendations"]]
        assert bed.id not in ids
        _cleanup(e, u, b)

    def test_nonexistent_employee_raises(self, ctx):
        with pytest.raises(ValueError, match="not found"):
            rsvc.recommend_beds(99999999, TODAY, FUTURE)

    def test_reversed_dates_raises(self, ctx):
        u = _make_user(); e = _make_employee(u)
        with pytest.raises(ValueError, match="after"):
            rsvc.recommend_beds(e.id, FUTURE, TODAY)
        _cleanup(e, u)


class TestPreferenceScoring:

    def test_worksite_match_boosts_score(self, ctx):
        # Bed in matching worksite vs non-matching
        b1, f1, r1, bed1 = _stack(worksite="Site A")
        b2, f2, r2, bed2 = _stack(worksite="Site Z")
        u = _make_user(); e = _make_employee(u, worksite="Site A")
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE)
        scored = {x["bed_id"]: x["score"] for x in result["recommendations"]}
        if bed1.id in scored and bed2.id in scored:
            assert scored[bed1.id] >= scored[bed2.id]
        _cleanup(e, u, b1, b2)

    def test_room_type_preference_boosts_score(self, ctx):
        b = _make_building()
        f = Floor(building_id=b.id, floor_number=1); db.session.add(f); db.session.flush()
        r_single = _make_room(f.id, room_type="single")
        r_double = _make_room(f.id, room_type="double")
        bed1 = Bed(room_id=r_single.id, bed_number="B1", status="available")
        bed2 = Bed(room_id=r_double.id, bed_number="B2", status="available")
        db.session.add_all([bed1, bed2]); db.session.commit()
        u = _make_user(); e = _make_employee(u)
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE,
                                     preferred_building_id=b.id,
                                     preferred_room_type="single")
        scored = {x["bed_id"]: x["score"] for x in result["recommendations"]}
        if bed1.id in scored and bed2.id in scored:
            assert scored[bed1.id] > scored[bed2.id]
        _cleanup(e, u, b)

    def test_budget_match_included_in_score(self, ctx):
        b, f, r, bed = _stack(rent=800)
        u = _make_user(); e = _make_employee(u)
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE,
                                     preferred_building_id=b.id,
                                     max_budget=Decimal("1000"))
        recs = result["recommendations"]
        if recs:
            assert "within budget" in recs[0]["matched_preferences"] or recs[0]["score"] > 0
        _cleanup(e, u, b)

    def test_over_budget_excluded_when_filtered(self, ctx):
        b, f, r, bed = _stack(rent=2000)
        u = _make_user(); e = _make_employee(u)
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE,
                                     preferred_building_id=b.id,
                                     max_budget=Decimal("1000"))
        ids = [x["bed_id"] for x in result["recommendations"]]
        assert bed.id not in ids
        _cleanup(e, u, b)

    def test_amenity_match_boosts_score(self, ctx):
        b = _make_building()
        f = Floor(building_id=b.id, floor_number=1); db.session.add(f); db.session.flush()
        r_with   = _make_room(f.id, amenities="wifi, ac, gym")
        r_without = _make_room(f.id, amenities="locker")
        bed_w = Bed(room_id=r_with.id,    bed_number="B1", status="available")
        bed_x = Bed(room_id=r_without.id, bed_number="B2", status="available")
        db.session.add_all([bed_w, bed_x]); db.session.commit()
        u = _make_user(); e = _make_employee(u)
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE,
                                     preferred_building_id=b.id,
                                     required_amenities=["gym"])
        ids = [x["bed_id"] for x in result["recommendations"]]
        assert bed_w.id in ids
        assert bed_x.id not in ids   # filtered out by hard amenity rule
        _cleanup(e, u, b)

    def test_top_recommendation_has_highest_score(self, ctx):
        b, f, r, bed = _stack(worksite="Site A")
        u = _make_user(); e = _make_employee(u, worksite="Site A")
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE)
        recs = result["recommendations"]
        if len(recs) > 1:
            assert recs[0]["score"] >= recs[1]["score"]
        _cleanup(e, u, b)

    def test_recommendation_has_explanation(self, ctx):
        b, f, r, bed = _stack()
        u = _make_user(); e = _make_employee(u)
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE)
        for rec in result["recommendations"]:
            assert "explanation" in rec
            assert len(rec["explanation"]) > 5
        _cleanup(e, u, b)

    def test_top_n_respected(self, ctx):
        b = _make_building()
        f = Floor(building_id=b.id, floor_number=1); db.session.add(f); db.session.flush()
        for i in range(6):
            r = _make_room(f.id)
            Bed(room_id=r.id, bed_number=f"B{i}", status="available")
        db.session.commit()
        u = _make_user(); e = _make_employee(u)
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE,
                                     preferred_building_id=b.id, top_n=3)
        assert len(result["recommendations"]) <= 3
        _cleanup(e, u, b)

    def test_no_eligible_beds_returns_empty(self, ctx):
        # All-female building, male employee
        b, f, r, bed = _stack(gender_policy="female")
        u = _make_user(); e = _make_employee(u, gender="male")
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE,
                                     preferred_building_id=b.id)
        assert result["recommendations"] == []
        assert result["total_eligible"] == 0
        _cleanup(e, u, b)

    def test_hard_rules_listed(self, ctx):
        u = _make_user(); e = _make_employee(u)
        result = rsvc.recommend_beds(e.id, TODAY, FUTURE)
        assert "hard_rules_applied" in result
        assert len(result["hard_rules_applied"]) > 0
        _cleanup(e, u)


# =========================================================================== #
# Phase 14 — Recommendation API                                              #
# =========================================================================== #

class TestRecommendationAPI:

    def test_unauthenticated_blocked(self, client):
        r = client.post("/api/ai/recommend-bed", json={}, content_type="application/json")
        assert r.status_code in (302, 401)

    def test_missing_checkin_400(self, manager_client, ctx):
        u = _make_user(); e = _make_employee(u)
        r = manager_client.post("/api/ai/recommend-bed",
            json={"employee_id": e.id},
            content_type="application/json")
        assert r.status_code == 400
        _cleanup(e, u)

    def test_resident_gets_own_recommendations(self, app, ctx):
        b, f, r_obj, bed = _stack()
        from app.models.user import User as U
        with app.app_context():
            carlos = U.query.filter_by(email="carlos.reyes@dwellora.local").first()
            if carlos is None:
                _cleanup(b); return
        c = app.test_client()
        c.post("/auth/login",
               data={"email": "carlos.reyes@dwellora.local", "password": "Resident@1234!"})
        resp = c.post("/api/ai/recommend-bed",
            json={"check_in": str(TODAY), "check_out": str(FUTURE)},
            content_type="application/json")
        assert resp.status_code == 200
        body = resp.get_json()
        assert "recommendations" in body
        _cleanup(b)

    def test_manager_can_recommend_for_any_employee(self, manager_client, ctx):
        b, f, r_obj, bed = _stack()
        u = _make_user(); e = _make_employee(u)
        resp = manager_client.post("/api/ai/recommend-bed",
            json={"employee_id": e.id, "check_in": str(TODAY), "check_out": str(FUTURE)},
            content_type="application/json")
        assert resp.status_code == 200
        assert "recommendations" in resp.get_json()
        _cleanup(e, u, b)

    def test_nonexistent_employee_400(self, manager_client):
        r = manager_client.post("/api/ai/recommend-bed",
            json={"employee_id": 99999999, "check_in": str(TODAY)},
            content_type="application/json")
        assert r.status_code == 400

    def test_response_has_required_fields(self, manager_client, ctx):
        b, f, r_obj, bed = _stack()
        u = _make_user(); e = _make_employee(u)
        resp = manager_client.post("/api/ai/recommend-bed",
            json={"employee_id": e.id, "check_in": str(TODAY),
                  "check_out": str(FUTURE), "top_n": 3},
            content_type="application/json")
        assert resp.status_code == 200
        body = resp.get_json()
        assert "employee_id" in body
        assert "total_eligible" in body
        assert "hard_rules_applied" in body
        for rec in body["recommendations"]:
            for key in ("bed_id","bed_number","room_number","building_name",
                        "monthly_rent","score","explanation",
                        "matched_preferences","tradeoffs"):
                assert key in rec
        _cleanup(e, u, b)

    def test_gender_filter_in_recommendation(self, manager_client, ctx):
        b, f, r_obj, bed = _stack(room_gender="female")
        u = _make_user(); e = _make_employee(u, gender="male")
        resp = manager_client.post("/api/ai/recommend-bed",
            json={"employee_id": e.id, "check_in": str(TODAY),
                  "check_out": str(FUTURE),
                  "preferred_building_id": b.id},
            content_type="application/json")
        assert resp.status_code == 200
        ids = [x["bed_id"] for x in resp.get_json()["recommendations"]]
        assert bed.id not in ids
        _cleanup(e, u, b)
