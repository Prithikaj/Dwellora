"""Test every reported broken action."""
import sys, re, json
sys.stdout.reconfigure(encoding='utf-8')

from app import create_app
from datetime import date, timedelta
from decimal import Decimal

app = create_app('development')

def login(c, role):
    creds = {
        'admin':    ('admin@dwellora.local',       'Admin@1234!'),
        'manager':  ('manager@dwellora.local',      'Manager@1234!'),
        'resident': ('carlos.reyes@dwellora.local', 'Resident@1234!'),
    }
    email, pw = creds[role]
    page = c.get('/auth/login')
    csrf = re.search(b'name="csrf_token" value="([^"]+)"', page.data)
    t = csrf.group(1).decode() if csrf else ''
    c.post('/auth/login', data={'email': email, 'password': pw, 'csrf_token': t}, follow_redirects=True)

def api(c, method, path, body=None):
    kw = {'follow_redirects': False, 'content_type': 'application/json'}
    if body is not None:
        kw['data'] = json.dumps(body)
    r = getattr(c, method.lower())(path, **kw)
    try:
        d = json.loads(r.data)
    except Exception:
        d = r.data[:300].decode('utf-8', errors='replace')
    return r.status_code, d

def chk(label, status, data, expected=(200, 201)):
    if isinstance(expected, int):
        expected = (expected,)
    ok = status in expected
    print(f'  {"PASS" if ok else "FAIL"} [{status}] {label}')
    if not ok:
        err = data.get('error', str(data)[:200]) if isinstance(data, dict) else str(data)[:200]
        print(f'       -> {err}')
    return ok

TODAY  = str(date.today())
FUTURE = str(date.today() + timedelta(days=60))
FAR    = str(date.today() + timedelta(days=200))

with app.app_context():
    from app.models.employee import Employee
    from app.models.building import Bed, Room, Floor
    from app.models.allocation import Allocation, AllocationRequest
    from app.models.maintenance import MaintenanceRequest, Technician
    from app.models.billing import Statement
    from app.services.search_service import search_vacant_beds
    from app.extensions import db
    from sqlalchemy import or_

    # Find unallocated employee
    today = date.today()
    allocated = {a.employee_id for a in Allocation.query.filter(
        Allocation.status.in_(['confirmed','checked_in']),
        Allocation.check_in_date <= today,
        or_(Allocation.check_out_date.is_(None), Allocation.check_out_date >= today)
    ).all()}
    free_emp = Employee.query.filter(~Employee.id.in_(allocated)).first()
    free_emp_id = free_emp.id if free_emp else None

    # Available bed
    beds, _ = search_vacant_beds(check_in=today, page=1, per_page=3)
    free_bed_id = beds[0]['bed_id'] if beds else None

    # Pending request
    req = AllocationRequest.query.filter_by(status='pending').first()
    req_id = req.id if req else None

    # Open maintenance
    maint = MaintenanceRequest.query.filter(
        MaintenanceRequest.status.in_(['open', 'assigned'])
    ).first()
    maint_id = maint.id if maint else None

    # Technician
    tech = Technician.query.filter_by(is_active=True).first()
    tech_id = tech.id if tech else None

    # Active allocation for checkin/handover test
    alloc = Allocation.query.filter(
        Allocation.status.in_(['confirmed', 'checked_in'])
    ).first()
    alloc_id = alloc.id if alloc else None

    # Employee with no pending statement
    stmt_emp = Employee.query.first()
    stmt_emp_id = stmt_emp.id if stmt_emp else None

    print(f"Test IDs: free_emp={free_emp_id}, free_bed={free_bed_id}")
    print(f"          req={req_id}, maint={maint_id}, tech={tech_id}")
    print(f"          alloc={alloc_id}, stmt_emp={stmt_emp_id}")

print('\n=== 1. ALLOCATION REQUEST APPROVE (admin+manager) ===')
with app.test_client() as c:
    login(c, 'manager')
    if req_id and free_bed_id:
        # First find a fresh available bed for far future
        with app.app_context():
            beds2, _ = search_vacant_beds(check_in=date.fromisoformat(FAR), page=1, per_page=3)
            approve_bed = beds2[0]['bed_id'] if beds2 else free_bed_id
        s, d = api(c, 'POST', f'/api/allocation-requests/{req_id}/approve',
                   {'bed_id': approve_bed, 'check_in_date': FAR,
                    'check_out_date': str(date.today() + timedelta(days=260))})
        chk('Approve allocation request', s, d, (200,))
    else:
        print('  SKIP - no pending request or free bed found')

print('\n=== 2. MAINTENANCE ASSIGN TECHNICIAN ===')
with app.test_client() as c:
    login(c, 'manager')
    if maint_id and tech_id:
        s, d = api(c, 'POST', f'/api/maintenance/{maint_id}/assign',
                   {'technician_id': tech_id, 'notes': 'Please check ASAP'})
        chk('Assign technician', s, d, (200,))
    else:
        print('  SKIP - no open maintenance or technician')

print('\n=== 3. BILLING GENERATE ===')
with app.test_client() as c:
    login(c, 'manager')
    yr, mo = 2027, 3
    # Charges bulk
    s, d = api(c, 'POST', '/api/billing/charges/bulk', {'year': yr, 'month': mo})
    chk('Billing bulk charges', s, d, (201,))
    # Statement for specific employee
    if stmt_emp_id:
        s, d = api(c, 'POST', '/api/billing/statements/generate',
                   {'employee_id': stmt_emp_id, 'year': yr, 'month': mo})
        chk('Billing statement generate', s, d, (201,))

print('\n=== 4. BED SEARCH ALLOCATE (find beds page) ===')
with app.test_client() as c:
    login(c, 'manager')
    if free_emp_id and free_bed_id:
        s, d = api(c, 'POST', '/api/allocations',
                   {'employee_id': free_emp_id, 'bed_id': free_bed_id,
                    'check_in_date': FAR, 'check_out_date': str(date.today() + timedelta(days=260))})
        chk('Create allocation (bed search)', s, d, (201,))
        # Grab the created allocation id for handover test
        new_alloc_id = d.get('id') if isinstance(d, dict) else None
    else:
        print('  SKIP - no free employee or bed')
        new_alloc_id = None

print('\n=== 5. INVENTORY HANDOVER ADD ITEM ===')
with app.test_client() as c:
    login(c, 'manager')
    test_alloc = new_alloc_id or alloc_id
    if test_alloc:
        s, d = api(c, 'POST', f'/api/allocations/{test_alloc}/inventory',
                   {'item_name': 'Room Key', 'quantity': 1,
                    'condition': 'good', 'handover_date': TODAY})
        chk('Add inventory item', s, d, (201,))
    else:
        print('  SKIP - no allocation found')

print('\n=== 6. RESIDENT ALLOCATE (find beds) ===')
with app.test_client() as c:
    login(c, 'resident')
    # Resident submits a request (not direct allocation)
    s, d = api(c, 'POST', '/api/allocation-requests',
               {'requested_check_in': FAR,
                'requested_check_out': str(date.today() + timedelta(days=260)),
                'requested_room_type': 'single'})
    chk('Resident submit request', s, d, (201, 400))  # 400 ok if already has one
    if s == 400 and d.get('error','').startswith('Employee'):
        print(f'       (Business rule: {d["error"]})')

print('\n=== 7. SPACE EXPLORER ALLOCATE ===')
with app.test_client() as c:
    login(c, 'manager')
    # Same as create allocation — test the API endpoint directly
    with app.app_context():
        from app.models.employee import Employee
        from app.models.allocation import Allocation
        from sqlalchemy import or_
        from datetime import date
        allocated2 = {a.employee_id for a in Allocation.query.filter(
            Allocation.status.in_(['confirmed','checked_in'])
        ).all()}
        emp2 = Employee.query.filter(~Employee.id.in_(allocated2)).first()
        emp2_id = emp2.id if emp2 else None
        beds3, _ = search_vacant_beds(check_in=date.fromisoformat(FAR), page=1, per_page=3)
        bed3_id = beds3[0]['bed_id'] if beds3 else None
    if emp2_id and bed3_id:
        s, d = api(c, 'POST', '/api/allocations',
                   {'employee_id': emp2_id, 'bed_id': bed3_id,
                    'check_in_date': FAR,
                    'check_out_date': str(date.today() + timedelta(days=260))})
        chk('Explorer allocate (API)', s, d, (201,))
    else:
        print('  SKIP - no free employee/bed after previous test')
