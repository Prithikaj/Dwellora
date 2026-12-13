"""Live test: simulate exactly what the browser does."""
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
    c.post('/auth/login', data={'email': email, 'password': pw, 'csrf_token': t}, follow_redirects=True)

def api_as_browser(c, method, path, body=None):
    """Simulate browser fetch() with the CSRF interceptor."""
    # Get the CSRF token from the meta tag (like the browser would)
    dashboard = c.get('/manager/dashboard', follow_redirects=False)
    meta = re.search(b'name="csrf-token" content="([^"]*)"', dashboard.data)
    csrf_val = meta.group(1).decode() if meta else ''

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
        d = r.data[:300].decode('utf-8', errors='replace')
    return r.status_code, d

from datetime import date, timedelta
FAR = str(date.today() + timedelta(days=200))
FAR2 = str(date.today() + timedelta(days=260))

with app.app_context():
    from app.models.employee import Employee
    from app.models.allocation import Allocation, AllocationRequest
    from app.models.maintenance import MaintenanceRequest, Technician
    from app.services.search_service import search_vacant_beds
    from app.extensions import db
    from sqlalchemy import or_

    today = date.today()
    allocated = {a.employee_id for a in Allocation.query.filter(
        Allocation.status.in_(['confirmed','checked_in']),
        Allocation.check_in_date <= today,
        or_(Allocation.check_out_date.is_(None), Allocation.check_out_date >= today)
    ).all()}
    free_emps = Employee.query.filter(~Employee.id.in_(allocated)).limit(5).all()
    free_emp_ids = [e.id for e in free_emps]
    beds, _ = search_vacant_beds(check_in=today, page=1, per_page=5)
    free_bed_ids = [b['bed_id'] for b in beds]
    pending_req = AllocationRequest.query.filter_by(status='pending').first()
    req_id = pending_req.id if pending_req else None
    open_maint = MaintenanceRequest.query.filter_by(status='open').first()
    maint_id = open_maint.id if open_maint else None
    tech = Technician.query.filter_by(is_active=True).first()
    tech_id = tech.id if tech else None
    print(f"free_emps={free_emp_ids}, free_beds={free_bed_ids}")
    print(f"req_id={req_id}, maint_id={maint_id}, tech_id={tech_id}")

results = []

# Test 1: Approve allocation request
print("\n--- Test: Approve Request ---")
with app.test_client() as c:
    login(c, 'manager')
    if req_id and free_bed_ids and free_emp_ids:
        s, d = api_as_browser(c, 'POST', f'/api/allocation-requests/{req_id}/approve',
                              {'bed_id': free_bed_ids[0], 'check_in_date': FAR, 'check_out_date': FAR2})
        ok = s in (200,201)
        print(f"  Status {s}: {'PASS' if ok else 'FAIL'}")
        if not ok: print(f"  Error: {d.get('error', d) if isinstance(d,dict) else d}")
        results.append(('Approve request', ok))

# Test 2: Maintenance assign
print("\n--- Test: Maintenance Assign ---")
with app.test_client() as c:
    login(c, 'manager')
    if maint_id and tech_id:
        s, d = api_as_browser(c, 'POST', f'/api/maintenance/{maint_id}/assign',
                              {'technician_id': tech_id})
        ok = s == 200
        print(f"  Status {s}: {'PASS' if ok else 'FAIL'}")
        if not ok: print(f"  Error: {d.get('error', d) if isinstance(d,dict) else d}")
        results.append(('Maintenance assign', ok))

# Test 3: Bed search allocate
print("\n--- Test: Bed Search Allocate ---")
with app.test_client() as c:
    login(c, 'manager')
    if free_emp_ids and free_bed_ids:
        s, d = api_as_browser(c, 'POST', '/api/allocations',
                              {'employee_id': free_emp_ids[0], 'bed_id': free_bed_ids[0],
                               'check_in_date': FAR, 'check_out_date': FAR2})
        ok = s == 201
        print(f"  Status {s}: {'PASS' if ok else 'FAIL'}")
        if not ok: print(f"  Error: {d.get('error', d) if isinstance(d,dict) else d}")
        results.append(('Bed search allocate', ok))

# Test 4: Add inventory handover
print("\n--- Test: Add Inventory Handover ---")
with app.test_client() as c:
    login(c, 'manager')
    alloc = Allocation.query.filter(Allocation.status.in_(['confirmed','checked_in'])).first()
    if alloc:
        s, d = api_as_browser(c, 'POST', f'/api/allocations/{alloc.id}/inventory',
                              {'item_name': 'Room Key', 'quantity': 1,
                               'condition': 'good', 'handover_date': str(date.today())})
        ok = s == 201
        print(f"  Status {s}: {'PASS' if ok else 'FAIL'}")
        if not ok: print(f"  Error: {d.get('error', d) if isinstance(d,dict) else d}")
        results.append(('Add inventory', ok))

# Summary
print(f"\n{'='*40}")
passed = sum(1 for _,ok in results if ok)
print(f"PASSED: {passed}/{len(results)}")
for name, ok in results:
    print(f"  {'OK' if ok else 'FAIL'} {name}")
