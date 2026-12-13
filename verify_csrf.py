"""Verify CSRF is working for all reported broken actions."""
import sys, re, json
sys.stdout.reconfigure(encoding='utf-8')

from app import create_app
from datetime import date, timedelta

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
    """Simulate what the browser does: sends JSON + X-CSRFToken header."""
    # Get CSRF token from a page (simulates meta tag)
    page = c.get('/manager/dashboard', follow_redirects=False)
    csrf_meta = re.search(b'name="csrf-token" content="([^"]*)"', page.data)
    csrf_val = csrf_meta.group(1).decode() if csrf_meta else ''

    kw = {
        'follow_redirects': False,
        'content_type': 'application/json',
        'headers': {'X-CSRFToken': csrf_val},
    }
    if body is not None:
        kw['data'] = json.dumps(body)
    r = getattr(c, method.lower())(path, **kw)
    try:
        d = json.loads(r.data)
    except Exception:
        d = r.data[:200].decode('utf-8', errors='replace')
    return r.status_code, d

def chk(label, status, data, ok_codes=(200, 201)):
    ok = status in ok_codes
    print(f'  {"PASS" if ok else "FAIL"} [{status}] {label}')
    if not ok:
        err = data.get('error', str(data)[:200]) if isinstance(data, dict) else str(data)[:200]
        print(f'       -> {err}')
    return ok

FAR = str(date.today() + timedelta(days=200))
FAR2 = str(date.today() + timedelta(days=260))

with app.app_context():
    from app.models.employee import Employee
    from app.models.allocation import Allocation, AllocationRequest
    from app.models.maintenance import MaintenanceRequest, Technician
    from app.services.search_service import search_vacant_beds
    from sqlalchemy import or_

    today = date.today()
    allocated = {a.employee_id for a in Allocation.query.filter(
        Allocation.status.in_(['confirmed', 'checked_in']),
        Allocation.check_in_date <= today,
        or_(Allocation.check_out_date.is_(None), Allocation.check_out_date >= today)
    ).all()}
    free_emps = Employee.query.filter(~Employee.id.in_(allocated)).limit(5).all()
    free_emp_ids = [e.id for e in free_emps]

    beds, _ = search_vacant_beds(check_in=today, page=1, per_page=10)
    free_bed_ids = [b['bed_id'] for b in beds]

    pending_req = AllocationRequest.query.filter_by(status='pending').first()
    req_id = pending_req.id if pending_req else None

    open_maint = MaintenanceRequest.query.filter(
        MaintenanceRequest.status.in_(['open'])
    ).first()
    maint_id = open_maint.id if open_maint else None

    tech = Technician.query.filter_by(is_active=True).first()
    tech_id = tech.id if tech else None

    active_alloc = Allocation.query.filter(
        Allocation.status.in_(['confirmed', 'checked_in'])
    ).first()
    alloc_id = active_alloc.id if active_alloc else None

    print(f'free_emps={free_emp_ids[:3]}, free_beds={free_bed_ids[:3]}')
    print(f'req_id={req_id}, maint_id={maint_id}, tech_id={tech_id}, alloc_id={alloc_id}')

pass_n = fail_n = 0

print('\n=== ALLOCATION REQUEST APPROVE ===')
with app.test_client() as c:
    login(c, 'manager')
    if req_id and free_bed_ids:
        s, d = api(c, 'POST', f'/api/allocation-requests/{req_id}/approve',
                   {'bed_id': free_bed_ids[0], 'check_in_date': FAR, 'check_out_date': FAR2})
        ok = chk('Approve request', s, d)
        if ok: pass_n += 1
        else: fail_n += 1
    else:
        print('  SKIP')

print('\n=== MAINTENANCE ASSIGN ===')
with app.test_client() as c:
    login(c, 'manager')
    if maint_id and tech_id:
        s, d = api(c, 'POST', f'/api/maintenance/{maint_id}/assign',
                   {'technician_id': tech_id})
        ok = chk('Assign technician', s, d)
        if ok: pass_n += 1
        else: fail_n += 1
    else:
        print('  SKIP')

print('\n=== BILLING GENERATE ===')
with app.test_client() as c:
    login(c, 'manager')
    yr, mo = 2027, 6
    s, d = api(c, 'POST', '/api/billing/charges/bulk', {'year': yr, 'month': mo})
    ok = chk('Bulk charges', s, d)
    if ok: pass_n += 1
    else: fail_n += 1

    if free_emp_ids:
        s, d = api(c, 'POST', '/api/billing/statements/generate',
                   {'employee_id': free_emp_ids[0], 'year': yr, 'month': mo})
        ok = chk('Generate statement', s, d, (201,))
        if ok: pass_n += 1
        else: fail_n += 1

print('\n=== ALLOCATION CREATE (bed search / explorer) ===')
with app.test_client() as c:
    login(c, 'manager')
    if free_emp_ids and free_bed_ids:
        s, d = api(c, 'POST', '/api/allocations',
                   {'employee_id': free_emp_ids[0], 'bed_id': free_bed_ids[0],
                    'check_in_date': FAR, 'check_out_date': FAR2})
        ok = chk('Create allocation', s, d, (201,))
        if ok: pass_n += 1
        else: fail_n += 1
        new_alloc_id = d.get('id') if isinstance(d, dict) and s == 201 else alloc_id
    else:
        print('  SKIP')
        new_alloc_id = alloc_id

print('\n=== INVENTORY HANDOVER ADD ITEM ===')
with app.test_client() as c:
    login(c, 'manager')
    if new_alloc_id:
        s, d = api(c, 'POST', f'/api/allocations/{new_alloc_id}/inventory',
                   {'item_name': 'Room Key', 'quantity': 1,
                    'condition': 'good', 'handover_date': str(date.today())})
        ok = chk('Add handover item', s, d, (201,))
        if ok: pass_n += 1
        else: fail_n += 1
    else:
        print('  SKIP')

print('\n=== RESIDENT SUBMIT REQUEST ===')
with app.test_client() as c:
    login(c, 'resident')
    # Cancel any existing pending request first
    from app.models.allocation import AllocationRequest
    with app.app_context():
        from app.models.user import User
        carlos = User.query.filter_by(email='carlos.reyes@dwellora.local').first()
        emp = carlos.employee if carlos else None
        if emp:
            existing = AllocationRequest.query.filter_by(
                employee_id=emp.id, status='pending').first()
            if existing:
                existing.status = 'cancelled'
                from app.extensions import db
                db.session.commit()
    s, d = api(c, 'POST', '/api/allocation-requests',
               {'requested_check_in': FAR, 'requested_check_out': FAR2})
    ok = chk('Resident submit request', s, d, (201,))
    if ok: pass_n += 1
    else: fail_n += 1

print(f'\n{"="*40}')
print(f'PASSED: {pass_n}  FAILED: {fail_n}')
if fail_n == 0:
    print('All actions work correctly!')
else:
    print('Some actions still have issues - check output above')
