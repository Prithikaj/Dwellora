"""
dwellora — Phase 2 model and database tests.

Tests:
  - All 22 tables exist in the database
  - Foreign key relationships traverse correctly
  - Unique constraints (employee_code, bed per room, etc.)
  - DB-level check constraints reject invalid values
  - Overlap exclusion constraint prevents double-booking
  - Password hashing
  - Seed data counts
"""

import pytest
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import (
    User, Employee, Building, BuildingPolicy, Floor, Room, Bed,
    AllocationRequest, Allocation, AllocationHistory,
    InventoryHandover, Technician, MaintenanceRequest,
    MaintenanceAssignment, MaintenanceHistory,
    RentConfiguration, MonthlyCharge, Statement,
    HiringPlan, Document, Notification, AuditLog,
)

TODAY = date.today()


# =========================================================================== #
# Helpers                                                                      #
# =========================================================================== #

import uuid

def _fresh_user(email: str, role: str = "resident") -> User:
    # Append a unique suffix to avoid collisions across test runs
    unique_email = f"{uuid.uuid4().hex[:8]}_{email}"
    u = User(full_name="Test User", email=unique_email, role=role)
    u.set_password("Test@12345")
    db.session.add(u)
    db.session.flush()
    return u


def _fresh_employee(user: User, code: str) -> Employee:
    unique_code = f"{code}_{uuid.uuid4().hex[:6]}"
    e = Employee(
        user_id=user.id, employee_code=unique_code,
        full_name=user.full_name, gender="male",
    )
    db.session.add(e)
    db.session.flush()
    return e


# =========================================================================== #
# Schema tests                                                                 #
# =========================================================================== #

class TestTablesExist:
    """Verify all 22 tables are present in the database."""

    EXPECTED_TABLES = [
        "users", "employees", "buildings", "building_policies",
        "floors", "rooms", "beds",
        "allocation_requests", "allocations", "allocation_history",
        "inventory_handovers",
        "technicians", "maintenance_requests",
        "maintenance_assignments", "maintenance_history",
        "rent_configurations", "monthly_charges", "statements",
        "hiring_plans", "documents", "notifications", "audit_logs",
    ]

    def test_all_tables_exist(self, app):
        with app.app_context():
            result = db.session.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public' ORDER BY tablename;"
                )
            ).fetchall()
            existing = {row[0] for row in result}
            for table in self.EXPECTED_TABLES:
                assert table in existing, f"Table '{table}' is missing from the database"

    def test_exclusion_constraint_exists(self, app):
        with app.app_context():
            result = db.session.execute(
                text(
                    "SELECT conname FROM pg_constraint "
                    "WHERE conname = 'uq_no_overlapping_active_allocations';"
                )
            ).fetchone()
            assert result is not None, "Exclusion constraint for overlapping allocations is missing"

    def test_btree_gist_extension_enabled(self, app):
        with app.app_context():
            result = db.session.execute(
                text("SELECT extname FROM pg_extension WHERE extname = 'btree_gist';")
            ).fetchone()
            assert result is not None, "btree_gist extension is not installed"


# =========================================================================== #
# User model tests                                                             #
# =========================================================================== #

class TestUserModel:

    def test_password_hashing(self, app):
        with app.app_context():
            u = User(full_name="Hash Test", email="hash_test@test.local", role="resident")
            u.set_password("SecurePass@99")
            assert u.password_hash != "SecurePass@99"
            assert u.check_password("SecurePass@99") is True
            assert u.check_password("wrongpassword") is False

    def test_password_too_short_raises(self, app):
        with app.app_context():
            u = User(full_name="Short", email="short@test.local", role="resident")
            with pytest.raises(ValueError, match="at least 8 characters"):
                u.set_password("abc")

    def test_role_properties(self, app):
        with app.app_context():
            u = User(full_name="Admin", email="rolecheck@test.local", role="admin")
            u.set_password("Admin@1234")
            assert u.is_admin is True
            assert u.is_manager is False
            assert u.is_resident is False

    def test_duplicate_email_rejected(self, app):
        with app.app_context():
            same_email = f"dup_test_{uuid.uuid4().hex[:8]}@test.local"
            u1 = User(full_name="Dup1", email=same_email, role="resident")
            u1.set_password("Test@12345")
            db.session.add(u1)
            db.session.flush()
            with pytest.raises(IntegrityError):
                u2 = User(full_name="Dup2", email=same_email, role="resident")
                u2.set_password("Test@12345")
                db.session.add(u2)
                db.session.flush()
            db.session.rollback()

    def test_invalid_role_rejected(self, app):
        with app.app_context():
            u = User(full_name="Bad Role", email="badrole_x@test.local", role="superuser")
            u.set_password("Admin@1234")
            db.session.add(u)
            with pytest.raises(IntegrityError):
                db.session.flush()
            db.session.rollback()


# =========================================================================== #
# Employee model tests                                                         #
# =========================================================================== #

class TestEmployeeModel:

    def test_unique_employee_code(self, app):
        with app.app_context():
            same_code = f"UNIQUE-{uuid.uuid4().hex[:8]}"
            u1 = _fresh_user("emp_uc_1@test.local")
            u2 = _fresh_user("emp_uc_2@test.local")
            e1 = Employee(user_id=u1.id, employee_code=same_code,
                          full_name=u1.full_name, gender="male")
            db.session.add(e1)
            db.session.flush()
            with pytest.raises(IntegrityError):
                e2 = Employee(user_id=u2.id, employee_code=same_code,
                              full_name=u2.full_name, gender="male")
                db.session.add(e2)
                db.session.flush()
            db.session.rollback()

    def test_invalid_gender_rejected(self, app):
        with app.app_context():
            u = _fresh_user("emp_bad_gender@test.local")
            e = Employee(user_id=u.id, employee_code="BAD-GENDER-01",
                         full_name="Bad", gender="unknown")
            db.session.add(e)
            with pytest.raises(IntegrityError):
                db.session.flush()
            db.session.rollback()

    def test_contract_dates_constraint(self, app):
        with app.app_context():
            u = _fresh_user("emp_dates@test.local")
            e = Employee(
                user_id=u.id, employee_code="BAD-DATES-01",
                full_name="Dates Test", gender="male",
                contract_start_date=date(2025, 6, 1),
                contract_end_date=date(2025, 1, 1),   # end before start
            )
            db.session.add(e)
            with pytest.raises(IntegrityError):
                db.session.flush()
            db.session.rollback()


# =========================================================================== #
# Building hierarchy tests                                                     #
# =========================================================================== #

class TestBuildingHierarchy:

    def test_building_floor_room_bed_traversal(self, app):
        with app.app_context():
            bldg = Building.query.filter_by(building_name="Alpha Tower").first()
            assert bldg is not None
            floors = bldg.floors.all()
            assert len(floors) >= 2
            rooms = floors[0].rooms.all()
            assert len(rooms) >= 1
            beds = rooms[0].beds.all()
            assert len(beds) >= 1

    def test_unique_room_number_per_floor(self, app):
        with app.app_context():
            floor = Floor.query.first()
            r = Room(floor_id=floor.id, room_number="DUPTEST-01",
                     room_type="single", capacity=1,
                     gender_eligibility="male", monthly_rent=Decimal("800"))
            db.session.add(r)
            db.session.flush()
            r2 = Room(floor_id=floor.id, room_number="DUPTEST-01",
                      room_type="double", capacity=2,
                      gender_eligibility="male", monthly_rent=Decimal("700"))
            db.session.add(r2)
            with pytest.raises(IntegrityError):
                db.session.flush()
            db.session.rollback()

    def test_invalid_room_type_rejected(self, app):
        with app.app_context():
            floor = Floor.query.first()
            r = Room(floor_id=floor.id, room_number="BAD-TYPE-01",
                     room_type="penthouse",   # invalid
                     capacity=1, gender_eligibility="male", monthly_rent=Decimal("0"))
            db.session.add(r)
            with pytest.raises(IntegrityError):
                db.session.flush()
            db.session.rollback()

    def test_unique_bed_per_room(self, app):
        with app.app_context():
            room = Room.query.first()
            b = Bed(room_id=room.id, bed_number="DUP-BED", status="available")
            db.session.add(b)
            db.session.flush()
            b2 = Bed(room_id=room.id, bed_number="DUP-BED", status="available")
            db.session.add(b2)
            with pytest.raises(IntegrityError):
                db.session.flush()
            db.session.rollback()


# =========================================================================== #
# Allocation overlap tests                                                     #
# =========================================================================== #

class TestAllocationOverlap:
    """
    The PostgreSQL exclusion constraint must reject overlapping
    confirmed/checked_in allocations for the same bed.
    Uses beds from rooms not allocated in seed data.
    """

    def _make_alloc(self, app, bed_id: int, emp_id: int,
                    check_in: date, check_out: date, status: str) -> Allocation:
        a = Allocation(
            employee_id=emp_id,
            bed_id=bed_id,
            check_in_date=check_in,
            check_out_date=check_out,
            status=status,
        )
        db.session.add(a)
        db.session.flush()
        return a

    def _free_bed(self):
        """Return a bed that has no current active allocations."""
        from sqlalchemy import not_, exists
        subq = (
            db.session.query(Allocation.bed_id)
            .filter(Allocation.status.in_(["confirmed", "checked_in"]))
            .subquery()
        )
        bed = (
            Bed.query
            .filter(Bed.status == "available")
            .filter(~Bed.id.in_(db.session.query(subq.c.bed_id)))
            .first()
        )
        return bed

    def test_no_overlap_different_beds(self, app):
        """Two allocations for different unoccupied beds — should succeed."""
        with app.app_context():
            # Find two free beds
            from sqlalchemy import not_
            subq = (
                db.session.query(Allocation.bed_id)
                .filter(Allocation.status.in_(["confirmed", "checked_in"]))
                .subquery()
            )
            free_beds = (
                Bed.query
                .filter(Bed.status == "available")
                .filter(~Bed.id.in_(db.session.query(subq.c.bed_id)))
                .limit(2)
                .all()
            )
            if len(free_beds) < 2:
                pytest.skip("Not enough free beds for this test")
            b1, b2 = free_beds
            u1 = _fresh_user("overlap_diff_1@test.local")
            u2 = _fresh_user("overlap_diff_2@test.local")
            e1 = _fresh_employee(u1, "OD-EMP-01")
            e2 = _fresh_employee(u2, "OD-EMP-02")
            # Far-future dates to avoid seed conflicts
            start = TODAY + timedelta(days=400)
            end   = TODAY + timedelta(days=430)
            a1 = self._make_alloc(app, b1.id, e1.id, start, end, "confirmed")
            a2 = self._make_alloc(app, b2.id, e2.id, start, end, "confirmed")
            db.session.commit()
            assert a1.id is not None
            assert a2.id is not None
            db.session.delete(a1)
            db.session.delete(a2)
            db.session.commit()

    def test_overlap_same_bed_rejected(self, app):
        """Two confirmed allocations for the same bed — constraint must reject."""
        with app.app_context():
            subq = (
                db.session.query(Allocation.bed_id)
                .filter(Allocation.status.in_(["confirmed", "checked_in"]))
                .subquery()
            )
            bed = (
                Bed.query
                .filter(Bed.status == "available")
                .filter(~Bed.id.in_(db.session.query(subq.c.bed_id)))
                .first()
            )
            if bed is None:
                pytest.skip("No free bed available")
            u1 = _fresh_user("overlap_same_1@test.local")
            u2 = _fresh_user("overlap_same_2@test.local")
            e1 = _fresh_employee(u1, "OS-EMP-01")
            e2 = _fresh_employee(u2, "OS-EMP-02")
            start = TODAY + timedelta(days=500)
            end   = TODAY + timedelta(days=530)
            self._make_alloc(app, bed.id, e1.id, start, end, "confirmed")
            db.session.commit()
            # Overlapping second allocation on same bed — MUST FAIL
            with pytest.raises(IntegrityError):
                self._make_alloc(app, bed.id, e2.id,
                                 start + timedelta(days=5),
                                 end + timedelta(days=10), "confirmed")
                db.session.flush()
            db.session.rollback()

    def test_cancelled_allocation_allows_overlap(self, app):
        """Cancelled allocation is excluded from constraint — new booking allowed."""
        with app.app_context():
            subq = (
                db.session.query(Allocation.bed_id)
                .filter(Allocation.status.in_(["confirmed", "checked_in"]))
                .subquery()
            )
            bed = (
                Bed.query
                .filter(Bed.status == "available")
                .filter(~Bed.id.in_(db.session.query(subq.c.bed_id)))
                .first()
            )
            if bed is None:
                pytest.skip("No free bed available")
            u1 = _fresh_user("overlap_cancel_1@test.local")
            u2 = _fresh_user("overlap_cancel_2@test.local")
            e1 = _fresh_employee(u1, "OC-EMP-01")
            e2 = _fresh_employee(u2, "OC-EMP-02")
            start = TODAY + timedelta(days=600)
            end   = TODAY + timedelta(days=630)
            a1 = self._make_alloc(app, bed.id, e1.id, start, end, "cancelled")
            db.session.commit()
            # New confirmed allocation — same dates, same bed, should succeed (prev cancelled)
            a2 = self._make_alloc(app, bed.id, e2.id, start, end, "confirmed")
            db.session.commit()
            assert a2.id is not None
            db.session.delete(a1)
            db.session.delete(a2)
            db.session.commit()


# =========================================================================== #
# Seed data integrity tests                                                    #
# =========================================================================== #

class TestSeedData:
    """Verify the seed script produced the expected data."""

    def test_user_counts(self, app):
        with app.app_context():
            assert User.query.count() >= 17        # 2 staff + 15 residents

    def test_employee_count(self, app):
        with app.app_context():
            assert Employee.query.count() >= 15

    def test_building_count(self, app):
        with app.app_context():
            assert Building.query.count() >= 3

    def test_floor_count(self, app):
        with app.app_context():
            assert Floor.query.count() >= 7

    def test_room_count(self, app):
        with app.app_context():
            assert Room.query.count() >= 17

    def test_bed_count(self, app):
        with app.app_context():
            assert Bed.query.count() >= 30

    def test_allocations_checked_in(self, app):
        with app.app_context():
            assert Allocation.query.filter_by(status="checked_in").count() >= 10

    def test_maintenance_requests_exist(self, app):
        with app.app_context():
            assert MaintenanceRequest.query.count() >= 5

    def test_statements_issued(self, app):
        with app.app_context():
            assert Statement.query.filter_by(status="issued").count() >= 10

    def test_hiring_plans_exist(self, app):
        with app.app_context():
            assert HiringPlan.query.count() >= 5

    def test_gender_policy_constraints(self, app):
        with app.app_context():
            male_bldg = Building.query.filter_by(building_name="Alpha Tower").first()
            assert male_bldg.gender_policy == "male"
            female_bldg = Building.query.filter_by(building_name="Beta Residences").first()
            assert female_bldg.gender_policy == "female"
            mixed_bldg = Building.query.filter_by(building_name="Gamma Court").first()
            assert mixed_bldg.gender_policy == "mixed"

    def test_allocation_history_exists(self, app):
        with app.app_context():
            assert AllocationHistory.query.count() >= 20   # 2 entries per allocation

    def test_documents_created(self, app):
        with app.app_context():
            assert Document.query.count() >= 16

    def test_notifications_created(self, app):
        with app.app_context():
            assert Notification.query.count() >= 5
