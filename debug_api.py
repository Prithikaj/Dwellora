"""Diagnose every reported broken API endpoint."""
import re, json
from app import create_app

app = create_app('development')

def get_csrf(c):
    page = c.get('/auth/login')
    m = re.search(b'name="csrf_token" value="([^"]+)"', page.data)
    return m.group(1).decode() if m else ''

def login(c, role):
    creds = {
        'admin':    ('admin@dwellora.local',        'Admin@1234!'),
        'manager':  ('manager@dwellora.local',       'Manager@1234!'),
        'resident': ('carlos.reyes@dwellora.local',  'Resident@1234!'),
    }
    email, pw = creds[role]
    token = get_csrf(c)
    r = c.post('/auth/login', data={'email': email, 'password': pw, 'csrf_token': token}, follow_redirects=True)
    return r.status_code == 200

def api(c, method, path, body=None, files=None, form=None):
    kw = {'follow_redirects': False}
    fn = getattr(c, method.lower())
    if body is not None:
        kw['json'] = body
        kw['content_type'] = 'application/json'
    if form:
        kw['data'] = form
    r = fn(path, **kw)
    try:
        data = json.loads(r.data)
    except Exception:
        data = r.data[:500].decode('utf-8', errors='replace')
    return r.status_code, data

def chk(label, status, data, expected=200):
    ok = status == expected
    icon = 'OK ' if ok else 'ERR'
    print(f'  {icon} [{status}] {label}')
    if not ok:
        print(f'       Response: {str(data)[:300]}')

from datetime import date, timedelta
TODAY = str(date.today())
FUTURE = str(date.today() + timedelta(days=30))

# ---- Find real IDs from seed data ----
with app.app_context():
    from app.models.employee import Employee
    from app.models.building import Building, Floor, Room, Bed
    from app.models.allocation import Allocation, AllocationRequest
    from app.extensions import db

    emp = Employee.query.first()
    emp_id = emp.id if emp else 1
    bed = Bed.query.filter_by(status='available').first()
    bed_id = bed.id if bed else 1
    alloc = Allocation.query.filter(Allocation.status.in_(['confirmed','checked_in'])).first()
    alloc_id = alloc.id if alloc else 1
    req = AllocationRequest.query.filter_by(status='pending').first()
    req_id = req.id if req else 1
    room = Room.query.filter_by(status='active').first()
    room_id = room.id if room else 1
    bldg = Building.query.filter_by(is_active=True).first()
    bldg_id = bldg.id if bldg else 1
    print(f'  Seed IDs: emp={emp_id}, bed={bed_id}, alloc={alloc_id}, req={req_id}, room={room_id}, bldg={bldg_id}')

print('\n=== ADMIN API ISSUES ===')
with app.test_client() as c:
    login(c, 'admin')

    # 1. NL search
    s, d = api(c, 'POST', '/api/ai/search', {'query': 'find available beds'})
    chk('NL search POST', s, d)

    # 2. AI agent
    s, d = api(c, 'POST', '/api/agent', {'query': 'find available beds today'})
    chk('AI agent POST', s, d)

    # 3. Allocation request submit
    s, d = api(c, 'POST', '/api/allocation-requests', {
        'employee_id': emp_id, 'requested_check_in': TODAY, 'requested_check_out': FUTURE
    })
    chk('Allocation request submit', s, d, expected=201)

print('\n=== MANAGER API ISSUES ===')
with app.test_client() as c:
    login(c, 'manager')

    # 1. NL search
    s, d = api(c, 'POST', '/api/ai/search', {'query': 'find available beds'})
    chk('NL search POST', s, d)

    # 2. AI agent
    s, d = api(c, 'POST', '/api/agent', {'query': 'show open maintenance requests'})
    chk('AI agent POST', s, d)

    # 3. Allocation request approve (need a pending request)
    s, d = api(c, 'POST', f'/api/allocation-requests/{req_id}/approve', {
        'bed_id': bed_id, 'check_in_date': TODAY, 'check_out_date': FUTURE
    })
    chk('Approve request', s, d)

    # 4. Maintenance assign technician
    from app.models.maintenance import MaintenanceRequest, Technician
    with app.app_context():
        mreq = MaintenanceRequest.query.filter_by(status='open').first()
        mreq_id = mreq.id if mreq else 1
        tech = Technician.query.filter_by(is_active=True).first()
        tech_id = tech.id if tech else 1
    s, d = api(c, 'POST', f'/api/maintenance/{mreq_id}/assign', {'technician_id': tech_id})
    chk('Maintenance assign technician', s, d)

    # 5. Create allocation directly
    s, d = api(c, 'POST', '/api/allocations', {
        'employee_id': emp_id, 'bed_id': bed_id,
        'check_in_date': TODAY, 'check_out_date': FUTURE
    })
    chk('Create allocation', s, d, expected=201)

    # 6. Billing bulk generate
    s, d = api(c, 'POST', '/api/billing/charges/bulk', {'year': date.today().year, 'month': date.today().month})
    chk('Billing bulk generate', s, d, expected=201)

    # 7. Billing statement generate
    s, d = api(c, 'POST', '/api/billing/statements/generate', {
        'employee_id': emp_id, 'year': date.today().year, 'month': date.today().month
    })
    chk('Billing statement generate', s, d, expected=201)

print('\n=== RESIDENT API ISSUES ===')
with app.test_client() as c:
    login(c, 'resident')

    # Find carlos employee and room
    with app.app_context():
        from app.models.user import User
        carlos_user = User.query.filter_by(email='carlos.reyes@dwellora.local').first()
        carlos_emp = carlos_user.employee if carlos_user else None
        carlos_emp_id = carlos_emp.id if carlos_emp else emp_id
        # Find his current room
        from app.models.allocation import Allocation as A
        from app.models.building import Bed as B, Room as R
        from sqlalchemy import or_
        alloc_c = db.session.query(A).filter(
            A.employee_id == carlos_emp_id,
            A.status.in_(['confirmed','checked_in'])
        ).first()
        carlos_room_id = alloc_c.bed.room.id if alloc_c and alloc_c.bed else room_id
        print(f'  Carlos: emp_id={carlos_emp_id}, room_id={carlos_room_id}')

    # 1. Submit maintenance request
    s, d = api(c, 'POST', '/api/maintenance', {
        'room_id': carlos_room_id,
        'category': 'electrical',
        'priority': 'medium',
        'description': 'The light bulb in my room is not working and needs replacing'
    })
    chk('Submit maintenance (resident)', s, d, expected=201)

    # 2. Submit allocation request
    s, d = api(c, 'POST', '/api/allocation-requests', {
        'requested_check_in': TODAY, 'requested_check_out': FUTURE,
        'requested_room_type': 'single'
    })
    chk('Submit allocation request (resident)', s, d, expected=201)
