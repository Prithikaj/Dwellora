"""Verify all reported broken endpoints now work."""
import sys, re, json
sys.stdout.reconfigure(encoding='utf-8')

from app import create_app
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
    r = c.post('/auth/login', data={'email': email, 'password': pw, 'csrf_token': t}, follow_redirects=True)
    return r.status_code == 200

def api(c, method, path, body=None):
    kw = {'follow_redirects': False, 'content_type': 'application/json'}
    if body: kw['data'] = json.dumps(body)
    r = getattr(c, method.lower())(path, **kw)
    try:
        d = json.loads(r.data)
    except Exception:
        d = r.data[:200].decode('utf-8', errors='replace')
    return r.status_code, d

def chk(label, status, data, expected=200):
    ok = status == expected
    icon = 'PASS' if ok else 'FAIL'
    print(f'  [{icon}] {label} -> {status}')
    if not ok:
        err = data.get('error', str(data)[:150]) if isinstance(data, dict) else str(data)[:150]
        print(f'         ERROR: {err}')
    return ok

from datetime import date, timedelta
TODAY  = str(date.today())
FUTURE = str(date.today() + timedelta(days=60))

# Get available test data
with app.app_context():
    from app.models.building import Bed, Room, Floor, Building
    from app.models.employee import Employee
    from app.models.allocation import AllocationRequest
    from app.models.maintenance import MaintenanceRequest, Technician
    from app.extensions import db

    # Find an unallocated employee
    from app.models.allocation import Allocation
    from sqlalchemy import or_
    today = date.today()
    allocated_emps = {
        a.employee_id for a in Allocation.query.filter(
            Allocation.status.in_(['confirmed','checked_in']),
            Allocation.check_in_date <= today,
            or_(Allocation.check_out_date.is_(None), Allocation.check_out_date >= today)
        ).all()
    }
    free_emp = Employee.query.filter(~Employee.id.in_(allocated_emps)).first()
    if not free_emp:
        free_emp = Employee.query.first()
    free_emp_id = free_emp.id

    # Find an available bed
    from app.services.search_service import search_vacant_beds
    beds_res, _ = search_vacant_beds(check_in=today, page=1, per_page=5)
    free_bed_id = beds_res[0]['bed_id'] if beds_res else None

    # Pending request
    pending_req = AllocationRequest.query.filter_by(status='pending').first()
    pending_req_id = pending_req.id if pending_req else None

    # Open maintenance request
    open_maint = MaintenanceRequest.query.filter_by(status='open').first()
    open_maint_id = open_maint.id if open_maint else None

    # Active technician
    tech = Technician.query.filter_by(is_active=True).first()
    tech_id = tech.id if tech else None

    # Carlos employee record
    from app.models.user import User
    carlos = User.query.filter_by(email='carlos.reyes@dwellora.local').first()
    carlos_emp = carlos.employee if carlos else None
    carlos_emp_id = carlos_emp.id if carlos_emp else None
    carlos_alloc = Allocation.query.filter(
        Allocation.employee_id == carlos_emp_id,
        Allocation.status.in_(['confirmed', 'checked_in'])
    ).first() if carlos_emp_id else None
    carlos_room_id = carlos_alloc.bed.room.id if carlos_alloc and carlos_alloc.bed else None

    print(f'Test data: free_emp={free_emp_id}, free_bed={free_bed_id}')
    print(f'           pending_req={pending_req_id}, open_maint={open_maint_id}, tech={tech_id}')
    print(f'           carlos_emp={carlos_emp_id}, carlos_room={carlos_room_id}')

pass_count = 0
fail_count = 0

print('\n=== ADMIN TESTS ===')
with app.test_client() as c:
    login(c, 'admin')
    tests = [
        ('NL Search',      'POST', '/api/ai/search',           {'query': 'find available beds'}, 200),
        ('AI Agent',       'POST', '/api/agent',               {'query': 'get occupancy data'}, 200),
    ]
    for label, method, path, body, exp in tests:
        s, d = api(c, method, path, body)
        ok = chk(label, s, d, exp)
        if ok: pass_count += 1
        else:  fail_count += 1

print('\n=== MANAGER TESTS ===')
with app.test_client() as c:
    login(c, 'manager')
    tests = [
        ('NL Search',              'POST', '/api/ai/search',                      {'query': 'find double rooms'}, 200),
        ('AI Agent',               'POST', '/api/agent',                          {'query': 'show maintenance queue'}, 200),
        ('Create allocation',      'POST', '/api/allocations',                    {'employee_id': free_emp_id, 'bed_id': free_bed_id, 'check_in_date': FUTURE, 'check_out_date': str(date.today() + timedelta(days=120))}, 201),
        ('Maintenance assign',     'POST', f'/api/maintenance/{open_maint_id}/assign', {'technician_id': tech_id}, 200),
        ('Billing bulk generate',  'POST', '/api/billing/charges/bulk',           {'year': 2027, 'month': 1}, 201),
        ('Billing stmt generate',  'POST', '/api/billing/statements/generate',    {'employee_id': free_emp_id, 'year': 2027, 'month': 1}, 201),
    ]
    for label, method, path, body, exp in tests:
        if None in (body or {}).values(): print(f'  [SKIP] {label} - no test data'); continue
        s, d = api(c, method, path, body)
        ok = chk(label, s, d, exp)
        if ok: pass_count += 1
        else:  fail_count += 1

    # Approve request (needs an available bed)
    if pending_req_id and free_bed_id:
        # Use a different bed than used above for create allocation
        beds2, _ = search_vacant_beds(check_in=date.fromisoformat(FUTURE), page=1, per_page=5)
        approve_bed = beds2[0]['bed_id'] if beds2 else free_bed_id
        s, d = api(c, 'POST', f'/api/allocation-requests/{pending_req_id}/approve',
                   {'bed_id': approve_bed, 'check_in_date': FUTURE, 'check_out_date': str(date.today() + timedelta(days=90))})
        ok = chk('Approve allocation request', s, d, 200)
        if ok: pass_count += 1
        else:  fail_count += 1

print('\n=== RESIDENT TESTS ===')
with app.test_client() as c:
    login(c, 'resident')
    tests = [
        ('Submit maintenance', 'POST', '/api/maintenance', {
            'room_id': carlos_room_id,
            'category': 'plumbing',
            'priority': 'medium',
            'description': 'The water tap in my bathroom keeps dripping and wasting water'
        }, 201),
        ('Submit alloc request', 'POST', '/api/allocation-requests', {
            'requested_check_in': str(date.today() + timedelta(days=100)),
            'requested_check_out': str(date.today() + timedelta(days=160)),
            'requested_room_type': 'single'
        }, 201),
    ]
    for label, method, path, body, exp in tests:
        if body and None in body.values(): print(f'  [SKIP] {label} - no test data'); continue
        s, d = api(c, method, path, body)
        ok = chk(label, s, d, exp)
        if ok: pass_count += 1
        else:  fail_count += 1

print(f'\n{"="*50}')
print(f'PASSED: {pass_count}  FAILED: {fail_count}')
