"""
dwellora — Database seed script.

Populates the database with realistic demo data:
  - 3 buildings (male, female, mixed)
  - 2+ floors per building
  - Multiple rooms per floor (various types)
  - Multiple beds per room
  - 1 admin, 1 manager, 15 resident employees
  - Allocations, maintenance requests, statements, hiring plans
  - Inventory handovers, documents, notifications

Run:
    $env:FLASK_ENV = "development"
    python seed/seed_data.py

No real personal information is used.
"""

import sys
import os
from pathlib import Path

# Allow running as a script from the project root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import date, datetime, timezone, timedelta
from decimal import Decimal

from app import create_app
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

def _make_user(full_name: str, email: str, password: str, role: str) -> User:
    u = User(full_name=full_name, email=email, role=role)
    u.set_password(password)
    return u


def _make_employee(user: User, code: str, **kwargs) -> Employee:
    return Employee(user_id=user.id, employee_code=code,
                    full_name=user.full_name, **kwargs)


# =========================================================================== #
# Main seed function                                                           #
# =========================================================================== #

def seed():
    app = create_app("development")
    with app.app_context():
        print("🌱  Starting dwellora seed...")

        # Safety: skip if data already exists
        if User.query.count() > 0:
            print("⚠️   Database already has data — skipping seed. "
                  "Run flask db downgrade + upgrade to reset.")
            return

        # ------------------------------------------------------------------ #
        # 1. Users                                                             #
        # ------------------------------------------------------------------ #
        admin_user = _make_user("Alice Admin", "admin@dwellora.local", "Admin@1234!", "admin")
        mgr_user   = _make_user("Bob Manager", "manager@dwellora.local", "Manager@1234!", "manager")

        resident_users = [
            _make_user("Carlos Reyes",    "carlos.reyes@dwellora.local",    "Resident@1234!", "resident"),
            _make_user("Diana Patel",     "diana.patel@dwellora.local",     "Resident@1234!", "resident"),
            _make_user("Ethan Okafor",    "ethan.okafor@dwellora.local",    "Resident@1234!", "resident"),
            _make_user("Fatima Hassan",   "fatima.hassan@dwellora.local",   "Resident@1234!", "resident"),
            _make_user("George Lin",      "george.lin@dwellora.local",      "Resident@1234!", "resident"),
            _make_user("Hannah Müller",   "hannah.muller@dwellora.local",   "Resident@1234!", "resident"),
            _make_user("Ivan Sokolov",    "ivan.sokolov@dwellora.local",    "Resident@1234!", "resident"),
            _make_user("Jasmine Torres",  "jasmine.torres@dwellora.local",  "Resident@1234!", "resident"),
            _make_user("Kevin Nguyen",    "kevin.nguyen@dwellora.local",    "Resident@1234!", "resident"),
            _make_user("Layla Ibrahim",   "layla.ibrahim@dwellora.local",   "Resident@1234!", "resident"),
            _make_user("Marco Ferretti",  "marco.ferretti@dwellora.local",  "Resident@1234!", "resident"),
            _make_user("Nadia Kovacs",    "nadia.kovacs@dwellora.local",    "Resident@1234!", "resident"),
            _make_user("Omar Al-Rashid",  "omar.alrashid@dwellora.local",   "Resident@1234!", "resident"),
            _make_user("Priya Sharma",    "priya.sharma@dwellora.local",    "Resident@1234!", "resident"),
            _make_user("Quinn Wallace",   "quinn.wallace@dwellora.local",   "Resident@1234!", "resident"),
        ]

        all_users = [admin_user, mgr_user] + resident_users
        for u in all_users:
            db.session.add(u)
        db.session.flush()   # get IDs without committing

        # ------------------------------------------------------------------ #
        # 2. Employee profiles for residents                                   #
        # ------------------------------------------------------------------ #
        emp_data = [
            # (code, gender, dept, designation, worksite, shift, contract_months_ago, contract_months_ahead)
            ("EMP-001", "male",   "Engineering",    "Software Engineer",   "Site A", "morning",   6, 18),
            ("EMP-002", "female", "HR",             "HR Specialist",       "Site B", "morning",   4, 20),
            ("EMP-003", "male",   "Operations",     "Operations Lead",     "Site A", "rotating",  3, 12),
            ("EMP-004", "female", "Finance",        "Financial Analyst",   "Site B", "morning",   8, 16),
            ("EMP-005", "male",   "Engineering",    "DevOps Engineer",     "Site A", "night",     5, 24),
            ("EMP-006", "female", "Administration", "Admin Officer",       "Site C", "morning",   2, 10),
            ("EMP-007", "male",   "Security",       "Security Supervisor", "Site A", "rotating",  7, 14),
            ("EMP-008", "female", "Marketing",      "Marketing Executive", "Site B", "morning",   1, 22),
            ("EMP-009", "male",   "Engineering",    "QA Engineer",         "Site A", "afternoon", 9, 15),
            ("EMP-010", "female", "Legal",          "Legal Counsel",       "Site C", "morning",   6, 18),
            ("EMP-011", "male",   "Procurement",    "Procurement Officer", "Site B", "morning",   3, 12),
            ("EMP-012", "female", "Engineering",    "Data Scientist",      "Site A", "morning",   5, 20),
            ("EMP-013", "male",   "Logistics",      "Logistics Manager",   "Site C", "rotating",  4, 16),
            ("EMP-014", "female", "HR",             "Talent Acquisition",  "Site B", "morning",   2, 24),
            ("EMP-015", "male",   "Operations",     "Site Coordinator",    "Site A", "morning",   6, 12),
        ]

        employees = []
        for i, (code, gender, dept, desig, ws, shift, months_back, months_fwd) in enumerate(emp_data):
            u = resident_users[i]
            e = Employee(
                user_id=u.id,
                employee_code=code,
                full_name=u.full_name,
                phone=f"+971-50-{1000000 + i:07d}",
                gender=gender,
                nationality="Unspecified",
                department=dept,
                designation=desig,
                worksite=ws,
                shift_timing=shift,
                contract_start_date=TODAY - timedelta(days=30 * months_back),
                contract_end_date=TODAY + timedelta(days=30 * months_fwd),
                visa_expiry_date=TODAY + timedelta(days=365),
                id_expiry_date=TODAY + timedelta(days=400),
            )
            db.session.add(e)
            employees.append(e)
        db.session.flush()

        # ------------------------------------------------------------------ #
        # 3. Buildings                                                         #
        # ------------------------------------------------------------------ #
        bldg_a = Building(
            building_name="Alpha Tower",
            address="123 Industrial Zone, Site A",
            worksite="Site A",
            gender_policy="male",
            description="Male-only accommodation — Site A",
            is_active=True,
        )
        bldg_b = Building(
            building_name="Beta Residences",
            address="456 Business Park, Site B",
            worksite="Site B",
            gender_policy="female",
            description="Female-only accommodation — Site B",
            is_active=True,
        )
        bldg_c = Building(
            building_name="Gamma Court",
            address="789 Civic Drive, Site C",
            worksite="Site C",
            gender_policy="mixed",
            description="Mixed accommodation — Site C (segregated floors)",
            is_active=True,
        )
        db.session.add_all([bldg_a, bldg_b, bldg_c])
        db.session.flush()

        # Building policies
        db.session.add_all([
            BuildingPolicy(building_id=bldg_a.id, policy_key="min_contract_months", policy_value="3",     description="Minimum contract duration to qualify"),
            BuildingPolicy(building_id=bldg_a.id, policy_key="guest_allowed",        policy_value="false", description="No overnight guests"),
            BuildingPolicy(building_id=bldg_b.id, policy_key="min_contract_months", policy_value="3",     description="Minimum contract duration"),
            BuildingPolicy(building_id=bldg_c.id, policy_key="min_contract_months", policy_value="1",     description="Short-term contracts accepted"),
            BuildingPolicy(building_id=bldg_c.id, policy_key="max_occupants",        policy_value="120",  description="Total capacity limit"),
        ])

        # ------------------------------------------------------------------ #
        # 4. Floors                                                            #
        # ------------------------------------------------------------------ #
        # Alpha Tower — 3 floors
        fa1 = Floor(building_id=bldg_a.id, floor_number=0, floor_name="Ground Floor")
        fa2 = Floor(building_id=bldg_a.id, floor_number=1, floor_name="First Floor")
        fa3 = Floor(building_id=bldg_a.id, floor_number=2, floor_name="Second Floor")

        # Beta Residences — 2 floors
        fb1 = Floor(building_id=bldg_b.id, floor_number=0, floor_name="Ground Floor")
        fb2 = Floor(building_id=bldg_b.id, floor_number=1, floor_name="First Floor")

        # Gamma Court — 2 floors
        fc1 = Floor(building_id=bldg_c.id, floor_number=0, floor_name="Ground Floor (Male)")
        fc2 = Floor(building_id=bldg_c.id, floor_number=1, floor_name="First Floor (Female)")

        db.session.add_all([fa1, fa2, fa3, fb1, fb2, fc1, fc2])
        db.session.flush()

        # ------------------------------------------------------------------ #
        # 5. Rooms                                                             #
        # ------------------------------------------------------------------ #
        rooms = []

        def _add_room(floor, number, room_type, capacity, gender, rent):
            r = Room(
                floor_id=floor.id,
                room_number=number,
                room_type=room_type,
                capacity=capacity,
                gender_eligibility=gender,
                monthly_rent=Decimal(str(rent)),
                status="active",
            )
            db.session.add(r)
            rooms.append(r)
            return r

        # Alpha Tower — male
        ra101 = _add_room(fa1, "A-101", "single",    1, "male", 1200)
        ra102 = _add_room(fa1, "A-102", "double",    2, "male",  900)
        ra103 = _add_room(fa1, "A-103", "triple",    3, "male",  750)
        ra201 = _add_room(fa2, "A-201", "double",    2, "male",  950)
        ra202 = _add_room(fa2, "A-202", "quad",      4, "male",  650)
        ra203 = _add_room(fa2, "A-203", "dormitory", 8, "male",  400)
        ra301 = _add_room(fa3, "A-301", "single",    1, "male", 1250)
        ra302 = _add_room(fa3, "A-302", "triple",    3, "male",  780)

        # Beta Residences — female
        rb101 = _add_room(fb1, "B-101", "single",    1, "female", 1200)
        rb102 = _add_room(fb1, "B-102", "double",    2, "female",  900)
        rb103 = _add_room(fb1, "B-103", "triple",    3, "female",  750)
        rb201 = _add_room(fb2, "B-201", "double",    2, "female",  950)
        rb202 = _add_room(fb2, "B-202", "quad",      4, "female",  650)

        # Gamma Court — mixed (segregated by floor)
        rc101 = _add_room(fc1, "C-101", "double",    2, "male",   850)
        rc102 = _add_room(fc1, "C-102", "triple",    3, "male",   700)
        rc201 = _add_room(fc2, "C-201", "double",    2, "female", 850)
        rc202 = _add_room(fc2, "C-202", "single",    1, "female",1150)

        db.session.flush()

        # ------------------------------------------------------------------ #
        # 6. Beds                                                              #
        # ------------------------------------------------------------------ #
        all_beds = []

        def _add_beds(room: Room) -> list:
            beds = []
            for i in range(1, room.capacity + 1):
                b = Bed(room_id=room.id, bed_number=str(i), status="available")
                db.session.add(b)
                beds.append(b)
            all_beds.extend(beds)
            return beds

        for r in rooms:
            _add_beds(r)

        db.session.flush()

        # ------------------------------------------------------------------ #
        # 7. Rent configurations                                               #
        # ------------------------------------------------------------------ #
        db.session.add_all([
            RentConfiguration(room_type="single",    monthly_rate=Decimal("1200"), calculation_basis="per_bed", effective_from=date(2024, 1, 1), is_active=True),
            RentConfiguration(room_type="double",    monthly_rate=Decimal("900"),  calculation_basis="per_bed", effective_from=date(2024, 1, 1), is_active=True),
            RentConfiguration(room_type="triple",    monthly_rate=Decimal("750"),  calculation_basis="per_bed", effective_from=date(2024, 1, 1), is_active=True),
            RentConfiguration(room_type="quad",      monthly_rate=Decimal("650"),  calculation_basis="per_bed", effective_from=date(2024, 1, 1), is_active=True),
            RentConfiguration(room_type="dormitory", monthly_rate=Decimal("400"),  calculation_basis="per_bed", effective_from=date(2024, 1, 1), is_active=True),
        ])

        # ------------------------------------------------------------------ #
        # 8. Allocations (confirmed, 10 residents allocated)                  #
        # ------------------------------------------------------------------ #
        # Pick the first bed from each of the first 10 single/double rooms
        def _first_bed(room: Room) -> Bed:
            return Bed.query.filter_by(room_id=room.id).order_by(Bed.id).first()

        alloc_rooms = [ra101, ra201, ra301, rb101, rb201, rc101, rc201,
                       ra102, rb102, rc202]
        alloc_employees = employees[:10]
        allocations = []

        for emp, room in zip(alloc_employees, alloc_rooms):
            bed = _first_bed(room)
            check_in  = TODAY - timedelta(days=60)
            check_out = TODAY + timedelta(days=90)
            alloc = Allocation(
                employee_id=emp.id,
                bed_id=bed.id,
                check_in_date=check_in,
                check_out_date=check_out,
                actual_check_in=datetime(
                    check_in.year, check_in.month, check_in.day,
                    9, 0, tzinfo=timezone.utc
                ),
                status="checked_in",
                approved_by=mgr_user.id,
            )
            db.session.add(alloc)
            allocations.append(alloc)

        db.session.flush()

        # Allocation history rows for each confirmed allocation
        for alloc in allocations:
            db.session.add(AllocationHistory(
                allocation_id=alloc.id,
                employee_id=alloc.employee_id,
                bed_id=alloc.bed_id,
                old_status=None,
                new_status="confirmed",
                changed_by_id=mgr_user.id,
                notes="Initial confirmation",
            ))
            db.session.add(AllocationHistory(
                allocation_id=alloc.id,
                employee_id=alloc.employee_id,
                bed_id=alloc.bed_id,
                old_status="confirmed",
                new_status="checked_in",
                changed_by_id=mgr_user.id,
                notes="Resident checked in",
            ))

        # ------------------------------------------------------------------ #
        # 9. Inventory handovers                                               #
        # ------------------------------------------------------------------ #
        for alloc in allocations[:5]:
            for item, qty in [("Room Key", 1), ("Locker Key", 1), ("Bedsheet Set", 2), ("Pillow", 1)]:
                db.session.add(InventoryHandover(
                    allocation_id=alloc.id,
                    employee_id=alloc.employee_id,
                    item_name=item,
                    quantity=qty,
                    condition_at_handover="good",
                    handover_date=TODAY - timedelta(days=60),
                    resident_acknowledged=True,
                ))

        # ------------------------------------------------------------------ #
        # 10. Technicians                                                      #
        # ------------------------------------------------------------------ #
        tech1 = Technician(full_name="Raj Kumar",      phone="+971-55-1000001", email="raj@dwellora.local",   speciality="electrical, plumbing", assigned_buildings="Building A, Building B", availability_status="available", is_active=True)
        tech2 = Technician(full_name="Ali Hassan",     phone="+971-55-1000002", email="ali@dwellora.local",   speciality="hvac, structural",     assigned_buildings="Building A, Building C", availability_status="busy",      is_active=True)
        tech3 = Technician(full_name="Pedro Santos",   phone="+971-55-1000003", email="pedro@dwellora.local", speciality="appliance, furniture",  assigned_buildings="Building B, Building C", availability_status="available", is_active=True)
        db.session.add_all([tech1, tech2, tech3])
        db.session.flush()

        # ------------------------------------------------------------------ #
        # 11. Maintenance requests                                             #
        # ------------------------------------------------------------------ #
        maint_data = [
            (employees[0], ra101, "electrical", "Light bulb not working in room A-101", "low",    "resolved"),
            (employees[1], rb101, "plumbing",   "Tap dripping in bathroom",             "medium",  "in_progress"),
            (employees[2], ra201, "hvac",        "Air conditioner not cooling",          "high",   "assigned"),
            (employees[3], rb102, "furniture",  "Wardrobe door hinge broken",           "low",    "open"),
            (employees[4], ra102, "appliance",  "Water heater not working",             "urgent", "in_progress"),
            (employees[5], rc201, "cleaning",   "Common area needs deep cleaning",      "low",    "open"),
            (employees[6], ra301, "structural", "Wall crack near window",               "high",   "open"),
        ]

        maint_requests = []
        for emp, room, cat, desc, prio, stat in maint_data:
            mr = MaintenanceRequest(
                employee_id=emp.id,
                room_id=room.id,
                category=cat,
                description=desc,
                priority=prio,
                status=stat,
                resolved_at=datetime.now(timezone.utc) if stat == "resolved" else None,
            )
            db.session.add(mr)
            maint_requests.append(mr)
        db.session.flush()

        # Assignments
        db.session.add(MaintenanceAssignment(request_id=maint_requests[0].id, technician_id=tech1.id, assigned_by_id=mgr_user.id, status="completed", completed_at=datetime.now(timezone.utc)))
        db.session.add(MaintenanceAssignment(request_id=maint_requests[1].id, technician_id=tech1.id, assigned_by_id=mgr_user.id, status="in_progress"))
        db.session.add(MaintenanceAssignment(request_id=maint_requests[2].id, technician_id=tech2.id, assigned_by_id=mgr_user.id, status="assigned"))
        db.session.add(MaintenanceAssignment(request_id=maint_requests[4].id, technician_id=tech3.id, assigned_by_id=mgr_user.id, status="in_progress"))

        # Maintenance history
        for mr in maint_requests:
            db.session.add(MaintenanceHistory(request_id=mr.id, old_status=None, new_status="open", changed_by_id=mr.employee_id, notes="Request submitted"))

        # ------------------------------------------------------------------ #
        # 12. Monthly charges & statements (last 2 months for 10 residents)   #
        # ------------------------------------------------------------------ #
        for emp, alloc in zip(alloc_employees, allocations):
            bed  = db.session.get(Bed, alloc.bed_id)
            room = db.session.get(Room, bed.room_id)
            rent = room.monthly_rent

            for months_ago in [2, 1]:
                target = TODAY - timedelta(days=30 * months_ago)
                yr, mo = target.year, target.month
                period_start = date(yr, mo, 1)
                # Last day of month
                if mo == 12:
                    period_end = date(yr + 1, 1, 1) - timedelta(days=1)
                else:
                    period_end = date(yr, mo + 1, 1) - timedelta(days=1)

                charge = MonthlyCharge(
                    employee_id=emp.id,
                    allocation_id=alloc.id,
                    billing_year=yr,
                    billing_month=mo,
                    billing_period_start=period_start,
                    billing_period_end=period_end,
                    base_rent=rent,
                    additional_charges=Decimal("50"),
                    deductions=Decimal("0"),
                    total_amount=rent + Decimal("50"),
                    charge_type="rent",
                )
                db.session.add(charge)

                stmt = Statement(
                    employee_id=emp.id,
                    billing_year=yr,
                    billing_month=mo,
                    period_start=period_start,
                    period_end=period_end,
                    total_rent=rent,
                    total_charges=Decimal("50"),
                    total_deductions=Decimal("0"),
                    net_payable=rent + Decimal("50"),
                    status="issued",
                    issued_at=datetime.now(timezone.utc),
                )
                db.session.add(stmt)

        # ------------------------------------------------------------------ #
        # 13. Hiring plans                                                     #
        # ------------------------------------------------------------------ #
        db.session.add_all([
            HiringPlan(department="Engineering",    building_id=bldg_a.id, worksite="Site A", expected_headcount=10, expected_joining_date=TODAY + timedelta(days=30),  expected_room_type="double", gender="male",   status="approved", created_by_id=mgr_user.id),
            HiringPlan(department="HR",             building_id=bldg_b.id, worksite="Site B", expected_headcount=5,  expected_joining_date=TODAY + timedelta(days=45),  expected_room_type="single", gender="female", status="approved", created_by_id=mgr_user.id),
            HiringPlan(department="Operations",     building_id=bldg_c.id, worksite="Site C", expected_headcount=8,  expected_joining_date=TODAY + timedelta(days=60),  expected_room_type="triple", gender="male",   status="draft",    created_by_id=mgr_user.id),
            HiringPlan(department="Administration", building_id=bldg_b.id, worksite="Site B", expected_headcount=4,  expected_joining_date=TODAY + timedelta(days=90),  expected_room_type="double", gender="female", status="draft",    created_by_id=mgr_user.id),
            HiringPlan(department="Security",       building_id=bldg_a.id, worksite="Site A", expected_headcount=6,  expected_joining_date=TODAY + timedelta(days=75),  expected_room_type="double", gender="male",   status="approved", created_by_id=mgr_user.id),
        ])

        # ------------------------------------------------------------------ #
        # 14. Documents                                                        #
        # ------------------------------------------------------------------ #
        for i, emp in enumerate(employees[:8]):
            db.session.add(Document(
                employee_id=emp.id,
                document_type="passport",
                document_number=f"P{10000000 + i}",
                expiry_date=TODAY + timedelta(days=400 + i * 30),
                verification_status="verified",
                verified_by_id=admin_user.id,
                verified_at=datetime.now(timezone.utc),
            ))
            db.session.add(Document(
                employee_id=emp.id,
                document_type="visa",
                document_number=f"V{20000000 + i}",
                expiry_date=TODAY + timedelta(days=365 + i * 30),
                verification_status="verified",
                verified_by_id=admin_user.id,
                verified_at=datetime.now(timezone.utc),
            ))

        # ------------------------------------------------------------------ #
        # 15. Notifications                                                    #
        # ------------------------------------------------------------------ #
        for emp, alloc in zip(alloc_employees[:5], allocations[:5]):
            user = emp.user
            db.session.add(Notification(
                user_id=user.id,
                title="Allocation Confirmed",
                message=f"Your accommodation has been confirmed. Check-in date: {alloc.check_in_date}.",
                notif_type="allocation",
                is_read=True,
                read_at=datetime.now(timezone.utc),
            ))

        db.session.add(Notification(
            user_id=mgr_user.id,
            title="New Maintenance Request",
            message="A new high-priority maintenance request has been submitted for Room A-201.",
            notif_type="maintenance",
            is_read=False,
        ))

        # ------------------------------------------------------------------ #
        # 16. Audit logs                                                       #
        # ------------------------------------------------------------------ #
        db.session.add(AuditLog(
            user_id=admin_user.id,
            entity_type="User",
            entity_id=admin_user.id,
            action="login",
            ip_address="127.0.0.1",
            description="Admin initial login",
        ))
        db.session.add(AuditLog(
            user_id=mgr_user.id,
            entity_type="Allocation",
            entity_id=allocations[0].id,
            action="approve",
            ip_address="127.0.0.1",
            description="Manager approved first allocation",
        ))

        # ------------------------------------------------------------------ #
        # 17. Allocation requests (pending, for 5 non-allocated employees)     #
        # ------------------------------------------------------------------ #
        for emp in employees[10:15]:
            db.session.add(AllocationRequest(
                employee_id=emp.id,
                preferred_building_id=bldg_a.id if emp.gender == "male" else bldg_b.id,
                requested_room_type="double",
                requested_check_in=TODAY + timedelta(days=7),
                requested_check_out=TODAY + timedelta(days=90),
                preferences="Prefer ground floor. Non-smoking.",
                status="pending",
            ))

        # ------------------------------------------------------------------ #
        # Commit everything                                                    #
        # ------------------------------------------------------------------ #
        db.session.commit()
        print("✅  Seed complete!")
        print(f"   Users:               {User.query.count()}")
        print(f"   Employees:           {Employee.query.count()}")
        print(f"   Buildings:           {Building.query.count()}")
        print(f"   Floors:              {Floor.query.count()}")
        print(f"   Rooms:               {Room.query.count()}")
        print(f"   Beds:                {Bed.query.count()}")
        print(f"   Allocations:         {Allocation.query.count()}")
        print(f"   Allocation Requests: {AllocationRequest.query.count()}")
        print(f"   Maintenance Reqs:    {MaintenanceRequest.query.count()}")
        print(f"   Monthly Charges:     {MonthlyCharge.query.count()}")
        print(f"   Statements:          {Statement.query.count()}")
        print(f"   Hiring Plans:        {HiringPlan.query.count()}")
        print(f"   Documents:           {Document.query.count()}")
        print(f"   Notifications:       {Notification.query.count()}")
        print(f"   Audit Logs:          {AuditLog.query.count()}")


if __name__ == "__main__":
    seed()
