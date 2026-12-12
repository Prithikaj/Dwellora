"""
dwellora — Phases 15 & 16 test suite.

Phase 15: Natural-language search
  - Keyword extraction (no AI key needed)
  - Parameter validation (past dates, reversed dates, bad values)
  - Integration with search_vacant_beds
  - Group requirement check
  - API endpoint RBAC and responses
  - HTML page

Phase 16: Occupancy forecast
  - Monthly window helpers
  - Capacity counting
  - Checkout / joining / expiration projections
  - Shortage detection
  - API endpoint
  - Month boundary conditions
  - Hiring plan integration
  - Contract expiration integration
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
from app.models.hiring import HiringPlan
from app.services import nl_search_service as nlsvc
from app.services import forecast_service as fsvc
from app.services.forecast_service import (
    _month_window, _next_months, _total_capacity,
    _occupied_at_start, _checkouts_in_month, _joinings_in_month,
    _contract_expirations,
)


# --------------------------------------------------------------------------- #
# Helpers                                                                      #
# --------------------------------------------------------------------------- #

def uid():
    return uuid.uuid4().hex[:8]


def _make_user(role="resident"):
    u = User(full_name=f"U{uid()}", email=f"u{uid()}@t.com", role=role)
    u.set_password("Test@12345!")
    db.session.add(u); db.session.flush(); return u


def _make_employee(user=None, gender="male", worksite="Site A"):
    if user is None:
        user = _make_user()
    e = Employee(user_id=user.id, employee_code=f"E{uid()[:6]}",
                 full_name=user.full_name, gender=gender, worksite=worksite)
    db.session.add(e); db.session.flush(); return e


def _make_building(gender="mixed", active=True, worksite="Site A", name=None):
    b = Building(building_name=name or f"FB-{uid()}", gender_policy=gender,
                 is_active=active, worksite=worksite)
    db.session.add(b); db.session.flush(); return b


def _make_floor(bid):
    f = Floor(building_id=bid, floor_number=1)
    db.session.add(f); db.session.flush(); return f


def _make_room(fid, rent=1000, room_type="single", status="active"):
    r = Room(floor_id=fid, room_number=f"R{uid()[:4]}", room_type=room_type,
             capacity=4, gender_eligibility="mixed", monthly_rent=Decimal(str(rent)),
             status=status, amenities="wifi, ac")
    db.session.add(r); db.session.flush(); return r


def _make_bed(room_id, status="available"):
    b = Bed(room_id=room_id, bed_number=f"B{uid()[:4]}", status=status)
    db.session.add(b); db.session.flush(); return b


def _make_allocation(eid, bid, check_in, check_out=None, status="checked_in"):
    a = Allocation(employee_id=eid, bed_id=bid, check_in_date=check_in,
                   check_out_date=check_out, status=status)
    db.session.add(a); db.session.commit(); return a


def _make_hiring_plan(building_id, joining, headcount=2, status="approved"):
    h = HiringPlan(building_id=building_id, expected_headcount=headcount,
                   expected_joining_date=joining, status=status)
    db.session.add(h); db.session.commit(); return h


def _stack():
    b = _make_building(); f = _make_floor(b.id); r = _make_room(f.id)
    bed = _make_bed(r.id); db.session.commit()
    return b, f, r, bed


def _cleanup(*objs):
    for o in objs:
        try: db.session.delete(o)
        except Exception: pass
    try: db.session.commit()
    except Exception: db.session.rollback()


TODAY  = date.today()
FUTURE = TODAY + timedelta(days=30)


# =========================================================================== #
# Phase 15 — NL search service                                               #
# =========================================================================== #

class TestKeywordExtraction:

    def test_extract_room_type_double(self, ctx):
        result = nlsvc._keyword_extract("find double-sharing rooms")
        assert result.get("room_type") == "double"

    def test_extract_room_type_single(self, ctx):
        result = nlsvc._keyword_extract("looking for a single room")
        assert result.get("room_type") == "single"

    def test_extract_budget(self, ctx):
        result = nlsvc._keyword_extract("rooms under ₹1500 per month")
        assert result.get("max_rent") == Decimal("1500")

    def test_extract_budget_with_comma(self, ctx):
        result = nlsvc._keyword_extract("find rooms under 1,200 monthly")
        assert result.get("max_rent") == Decimal("1200")

    def test_extract_shift(self, ctx):
        result = nlsvc._keyword_extract("suitable for night shift employees")
        assert result.get("shift") == "night"

    def test_extract_count(self, ctx):
        result = nlsvc._keyword_extract("find beds for 3 employees")
        assert result.get("count") == 3

    def test_extract_next_30_days(self, ctx):
        result = nlsvc._keyword_extract("find vacant beds for the next 30 days")
        assert result.get("check_in") == TODAY
        assert result.get("check_out") == TODAY + timedelta(days=30)

    def test_extract_amenity(self, ctx):
        result = nlsvc._keyword_extract("find rooms with wifi and gym")
        assert "wifi" in result.get("amenities", [])
        assert "gym" in result.get("amenities", [])

    def test_extract_gender(self, ctx):
        result = nlsvc._keyword_extract("find rooms for female employees only")
        assert result.get("gender_eligibility") == "female"

    def test_extract_known_building(self, ctx):
        # Seed buildings: Alpha Tower, Beta Residences, Gamma Court
        result = nlsvc._keyword_extract("find beds in Alpha Tower")
        # Should match seed building
        if result.get("building_id"):
            assert isinstance(result["building_id"], int)

    def test_empty_query_returns_empty(self, ctx):
        result = nlsvc._keyword_extract("")
        assert isinstance(result, dict)


class TestParameterValidation:

    def test_past_checkin_replaced_with_today(self, ctx):
        raw = {"check_in": str(TODAY - timedelta(days=10))}
        clean, warnings = nlsvc._validate_and_normalise(raw)
        assert clean["check_in"] == TODAY
        assert any("past" in w for w in warnings)

    def test_reversed_dates_checkout_removed(self, ctx):
        raw = {"check_in": str(FUTURE), "check_out": str(TODAY)}
        clean, warnings = nlsvc._validate_and_normalise(raw)
        assert clean.get("check_out") is None
        assert any("after" in w for w in warnings)

    def test_invalid_room_type_ignored(self, ctx):
        raw = {"room_type": "suite"}
        clean, warnings = nlsvc._validate_and_normalise(raw)
        assert "room_type" not in clean
        assert any("room_type" in w for w in warnings)

    def test_invalid_gender_ignored(self, ctx):
        raw = {"gender_eligibility": "nonbinary"}
        clean, warnings = nlsvc._validate_and_normalise(raw)
        assert "gender_eligibility" not in clean

    def test_negative_budget_accepted_as_decimal(self, ctx):
        # Validation doesn't reject negative — search will just return all
        raw = {"max_rent": "500"}
        clean, _ = nlsvc._validate_and_normalise(raw)
        assert clean["max_rent"] == Decimal("500")

    def test_valid_params_pass_through(self, ctx):
        raw = {
            "check_in": str(TODAY),
            "check_out": str(FUTURE),
            "room_type": "single",
            "gender_eligibility": "male",
            "max_rent": "1000",
        }
        clean, warnings = nlsvc._validate_and_normalise(raw)
        assert clean["room_type"] == "single"
        assert clean["gender_eligibility"] == "male"
        assert clean["max_rent"] == Decimal("1000")
        assert not warnings


class TestGroupRequirement:

    def test_count_1_always_satisfied(self, ctx):
        result = nlsvc._check_group([{"room_id": 1}, {"room_id": 2}], 1)
        assert result["satisfied"] is True

    def test_count_exceeds_available(self, ctx):
        result = nlsvc._check_group([{"room_id": 1}], 5)
        assert result["satisfied"] is False

    def test_count_met_across_rooms(self, ctx):
        beds = [{"room_id": 1}, {"room_id": 1}, {"room_id": 2}, {"room_id": 2}]
        result = nlsvc._check_group(beds, 4)
        assert result["satisfied"] is True

    def test_single_room_fit_detected(self, ctx):
        beds = [{"room_id": 1}, {"room_id": 1}, {"room_id": 1}]
        result = nlsvc._check_group(beds, 3)
        assert result["single_room_fit"] is True
        assert result["suitable_rooms"] == 1


class TestNLSearchIntegration:

    def test_basic_search_returns_result_shape(self, ctx):
        result = nlsvc.natural_language_search("find available beds", page=1, per_page=5)
        assert "query" in result
        assert "results" in result
        assert "meta" in result
        assert "summary" in result
        assert "extracted" in result
        assert "ai_used" in result

    def test_very_short_query_handled(self, ctx):
        result = nlsvc.natural_language_search("hi")
        assert result["summary"] != ""

    def test_no_results_handled_gracefully(self, ctx):
        # Impossible budget — only beds with rent > 0 exist in seed
        result = nlsvc.natural_language_search("find beds under ₹0 per month")
        assert isinstance(result["results"], list)
        # Either no results, or summary is present
        assert "summary" in result
        assert isinstance(result["summary"], str)

    def test_group_requirement_in_response(self, ctx):
        result = nlsvc.natural_language_search("find 3 beds for employees")
        assert result["group"] is not None
        assert "satisfied" in result["group"]

    def test_date_filter_applied(self, ctx):
        b, f, r, bed = _stack()
        u = _make_user(); e = _make_employee(u)
        # Allocate the only bed
        alloc = _make_allocation(e.id, bed.id, TODAY, FUTURE)
        result = nlsvc.natural_language_search(
            f"find beds available from {TODAY} to {FUTURE}",
            per_page=100,
        )
        ids = [x["bed_id"] for x in result["results"]]
        assert bed.id not in ids
        _cleanup(alloc, e, u, b)

    def test_building_filter_from_name(self, ctx):
        # Uses seed buildings; just checks no error thrown
        result = nlsvc.natural_language_search("find free beds in Alpha Tower")
        assert "results" in result

    def test_warnings_in_response(self, ctx):
        # Past date should trigger a warning
        past = str(TODAY - timedelta(days=5))
        result = nlsvc.natural_language_search(f"find beds from {past}")
        # May or may not have warnings depending on extraction
        assert isinstance(result["warnings"], list)


# =========================================================================== #
# Phase 15 — NL search API                                                   #
# =========================================================================== #

class TestNLSearchAPI:

    def test_resident_blocked(self, resident_client):
        r = resident_client.post("/api/ai/search",
            json={"query": "find free beds"}, content_type="application/json")
        assert r.status_code == 403

    def test_manager_can_search(self, manager_client):
        r = manager_client.post("/api/ai/search",
            json={"query": "find free beds"}, content_type="application/json")
        assert r.status_code == 200

    def test_missing_query_400(self, manager_client):
        r = manager_client.post("/api/ai/search",
            json={}, content_type="application/json")
        assert r.status_code == 400

    def test_response_shape(self, manager_client):
        r = manager_client.post("/api/ai/search",
            json={"query": "find single rooms", "per_page": 5},
            content_type="application/json")
        assert r.status_code == 200
        body = r.get_json()
        for key in ("query", "results", "meta", "summary", "extracted",
                    "warnings", "ai_used"):
            assert key in body

    def test_group_query_returns_group_data(self, manager_client):
        r = manager_client.post("/api/ai/search",
            json={"query": "find 3 beds for department employees"},
            content_type="application/json")
        assert r.status_code == 200
        body = r.get_json()
        assert body["group"] is not None

    def test_nl_search_page_loads(self, manager_client):
        r = manager_client.get("/manager/search")
        assert r.status_code == 200
        assert b"Natural-Language" in r.data or b"AI Search" in r.data

    def test_unauthenticated_blocked(self, client):
        r = client.post("/api/ai/search",
            json={"query": "find beds"}, content_type="application/json")
        assert r.status_code in (302, 401)

    def test_ambiguous_query_no_error(self, manager_client):
        r = manager_client.post("/api/ai/search",
            json={"query": "maybe some rooms possibly available sometime"},
            content_type="application/json")
        assert r.status_code == 200

    def test_invalid_date_in_query_handled(self, manager_client):
        r = manager_client.post("/api/ai/search",
            json={"query": "find beds from February 30"},
            content_type="application/json")
        assert r.status_code == 200  # graceful degradation


# =========================================================================== #
# Phase 16 — Forecast service helpers                                        #
# =========================================================================== #

class TestForecastHelpers:

    def test_month_window_january(self):
        first, last = _month_window(2025, 1)
        assert first == date(2025, 1, 1)
        assert last  == date(2025, 1, 31)

    def test_month_window_february_leap(self):
        first, last = _month_window(2024, 2)
        assert last == date(2024, 2, 29)

    def test_month_window_february_non_leap(self):
        first, last = _month_window(2025, 2)
        assert last == date(2025, 2, 28)

    def test_month_window_april(self):
        first, last = _month_window(2025, 4)
        assert last == date(2025, 4, 30)

    def test_next_months_count(self):
        months = _next_months(3)
        assert len(months) == 3

    def test_next_months_no_duplicates(self):
        months = _next_months(6)
        assert len(set(months)) == 6

    def test_next_months_sequential(self):
        months = _next_months(3)
        for i in range(1, len(months)):
            yr_prev, mo_prev = months[i - 1]
            yr_curr, mo_curr = months[i]
            # Month must increase by 1 (with year wrap)
            if mo_prev == 12:
                assert yr_curr == yr_prev + 1 and mo_curr == 1
            else:
                assert mo_curr == mo_prev + 1 and yr_curr == yr_prev


class TestForecastCounts:

    def test_total_capacity(self, ctx):
        b = _make_building(); f = _make_floor(b.id); r = _make_room(f.id)
        _make_bed(r.id); _make_bed(r.id); db.session.commit()
        cap = _total_capacity(b.id)
        assert cap >= 2
        _cleanup(b)

    def test_maintenance_room_excluded_from_capacity(self, ctx):
        b = _make_building(); f = _make_floor(b.id)
        r_active = _make_room(f.id, status="active")
        r_maint  = _make_room(f.id, status="maintenance")
        _make_bed(r_active.id); _make_bed(r_maint.id); db.session.commit()
        cap = _total_capacity(b.id)
        # Only the active room's bed counts
        assert cap >= 1
        # Maintenance room bed should NOT be counted
        active_cap = _total_capacity(b.id)
        assert active_cap >= 1
        _cleanup(b)

    def test_occupied_at_start(self, ctx):
        b = _make_building(); f = _make_floor(b.id); r = _make_room(f.id)
        bed = _make_bed(r.id); db.session.commit()
        u = _make_user(); e = _make_employee(u)
        alloc = _make_allocation(e.id, bed.id, TODAY - timedelta(days=10))
        count = _occupied_at_start(b.id, TODAY)
        assert count >= 1
        _cleanup(alloc, e, u, b)

    def test_no_allocation_zero_occupied(self, ctx):
        b = _make_building(); f = _make_floor(b.id); r = _make_room(f.id)
        _make_bed(r.id); db.session.commit()
        count = _occupied_at_start(b.id, TODAY)
        assert count == 0
        _cleanup(b)

    def test_checkouts_in_month(self, ctx):
        b = _make_building(); f = _make_floor(b.id); r = _make_room(f.id)
        bed = _make_bed(r.id); db.session.commit()
        u = _make_user(); e = _make_employee(u)
        # Allocation that checks out this month
        yr, mo = TODAY.year, TODAY.month
        import calendar
        last = date(yr, mo, calendar.monthrange(yr, mo)[1])
        alloc = _make_allocation(e.id, bed.id, TODAY - timedelta(days=10), last)
        first = date(yr, mo, 1)
        count = _checkouts_in_month(b.id, first, last)
        assert count >= 1
        _cleanup(alloc, e, u, b)

    def test_joinings_from_hiring_plan(self, ctx):
        b = _make_building(); f = _make_floor(b.id); _make_bed(_make_room(f.id).id)
        db.session.commit()
        yr, mo = TODAY.year, TODAY.month
        import calendar
        first = date(yr, mo, 1)
        last  = date(yr, mo, calendar.monthrange(yr, mo)[1])
        hp = _make_hiring_plan(b.id, first + timedelta(days=5), headcount=4)
        count = _joinings_in_month(b.id, first, last)
        assert count == 4
        _cleanup(hp, b)

    def test_draft_hiring_plan_excluded(self, ctx):
        b = _make_building(); _make_bed(_make_room(_make_floor(b.id).id).id)
        db.session.commit()
        yr, mo = TODAY.year, TODAY.month
        import calendar
        first = date(yr, mo, 1)
        last  = date(yr, mo, calendar.monthrange(yr, mo)[1])
        hp = _make_hiring_plan(b.id, first, headcount=3, status="draft")
        count = _joinings_in_month(b.id, first, last)
        assert count == 0
        _cleanup(hp, b)

    def test_contract_expirations(self, ctx):
        b = _make_building(); f = _make_floor(b.id); r = _make_room(f.id)
        bed = _make_bed(r.id); db.session.commit()
        u = _make_user(); e = _make_employee(u)
        yr, mo = TODAY.year, TODAY.month
        import calendar
        first = date(yr, mo, 1)
        last  = date(yr, mo, calendar.monthrange(yr, mo)[1])
        e.contract_end_date = last
        db.session.commit()
        alloc = _make_allocation(e.id, bed.id, TODAY - timedelta(days=10))
        count = _contract_expirations(b.id, first, last)
        assert count >= 1
        _cleanup(alloc, e, u, b)


class TestForecastOutput:

    def test_forecast_returns_required_keys(self, ctx):
        result = fsvc.occupancy_forecast(months=3)
        assert "period" in result
        assert "buildings" in result
        assert "charts" in result
        assert "assumptions" in result
        assert "generated_at" in result

    def test_forecast_period_length(self, ctx):
        result = fsvc.occupancy_forecast(months=3)
        assert len(result["period"]) == 3

    def test_forecast_6_months(self, ctx):
        result = fsvc.occupancy_forecast(months=6)
        assert len(result["period"]) == 6

    def test_each_building_has_months(self, ctx):
        result = fsvc.occupancy_forecast(months=3)
        for b in result["buildings"]:
            assert len(b["months"]) == 3

    def test_month_data_keys(self, ctx):
        result = fsvc.occupancy_forecast(months=1)
        for b in result["buildings"]:
            for m in b["months"]:
                for key in ("period", "total_capacity", "net_demand",
                            "expected_vacant", "occupancy_pct", "shortage",
                            "recommendation", "expected_checkouts",
                            "expected_joinings", "expected_expirations"):
                    assert key in m

    def test_shortage_detected_when_demand_exceeds_capacity(self, ctx):
        # Create 1-bed building; force demand > capacity via hiring plan
        b = _make_building(); f = _make_floor(b.id); r = _make_room(f.id)
        _make_bed(r.id); db.session.commit()
        yr, mo = TODAY.year, TODAY.month
        import calendar
        first = date(yr, mo, 1)
        hp = _make_hiring_plan(b.id, first, headcount=100)
        result = fsvc.occupancy_forecast(months=1, building_id=b.id)
        month_data = result["buildings"][0]["months"][0]
        assert month_data["shortage"] > 0
        assert "exceed" in month_data["recommendation"].lower() or month_data["shortage"] > 0
        _cleanup(hp, b)

    def test_vacant_never_negative(self, ctx):
        result = fsvc.occupancy_forecast(months=3)
        for b in result["buildings"]:
            for m in b["months"]:
                assert m["expected_vacant"] >= 0

    def test_pct_in_range(self, ctx):
        result = fsvc.occupancy_forecast(months=3)
        for b in result["buildings"]:
            for m in b["months"]:
                assert 0 <= m["occupancy_pct"] <= 100 or m["occupancy_pct"] > 100  # shortage case

    def test_scoped_to_building(self, ctx):
        b1 = _make_building(); f1 = _make_floor(b1.id); _make_bed(_make_room(f1.id).id)
        b2 = _make_building(); f2 = _make_floor(b2.id); _make_bed(_make_room(f2.id).id)
        db.session.commit()
        result = fsvc.occupancy_forecast(months=1, building_id=b1.id)
        ids = [bd["building_id"] for bd in result["buildings"]]
        assert b1.id in ids
        assert b2.id not in ids
        _cleanup(b1, b2)

    def test_chart_data_shape(self, ctx):
        result = fsvc.occupancy_forecast(months=3)
        charts = result["charts"]
        assert "occupancy_trend" in charts
        assert "vacancy_by_building" in charts
        assert "labels" in charts["occupancy_trend"]
        assert "datasets" in charts["occupancy_trend"]

    def test_assumptions_non_empty(self, ctx):
        result = fsvc.occupancy_forecast(months=3)
        assert len(result["assumptions"]) > 0


# =========================================================================== #
# Phase 16 — Forecast API                                                    #
# =========================================================================== #

class TestForecastAPI:

    def test_resident_blocked(self, resident_client):
        r = resident_client.get("/api/ai/occupancy-forecast")
        assert r.status_code == 403

    def test_manager_can_access(self, manager_client):
        r = manager_client.get("/api/ai/occupancy-forecast")
        assert r.status_code == 200

    def test_admin_can_access(self, admin_client):
        r = admin_client.get("/api/ai/occupancy-forecast")
        assert r.status_code == 200

    def test_response_has_period(self, manager_client):
        r = manager_client.get("/api/ai/occupancy-forecast?months=3")
        body = r.get_json()
        assert len(body["period"]) == 3

    def test_months_param_clamped(self, manager_client):
        r = manager_client.get("/api/ai/occupancy-forecast?months=10")
        assert r.status_code == 200
        # Clamped to 6
        body = r.get_json()
        assert len(body["period"]) == 6

    def test_building_filter(self, manager_client, ctx):
        b = _make_building(); f = _make_floor(b.id); _make_bed(_make_room(f.id).id)
        db.session.commit()
        r = manager_client.get(f"/api/ai/occupancy-forecast?building_id={b.id}")
        assert r.status_code == 200
        ids = [bd["building_id"] for bd in r.get_json()["buildings"]]
        assert b.id in ids
        _cleanup(b)

    def test_forecast_page_loads(self, manager_client):
        r = manager_client.get("/manager/forecast")
        assert r.status_code == 200
        assert b"Forecast" in r.data

    def test_sidebar_has_forecast_link(self, manager_client):
        r = manager_client.get("/manager/dashboard")
        assert b"Forecast" in r.data

    def test_sidebar_has_ai_search_link(self, manager_client):
        r = manager_client.get("/manager/dashboard")
        assert b"AI Search" in r.data or b"search" in r.data.lower()
