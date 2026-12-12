"""Debug all portal routes using Flask test client (no live server needed)."""
import re
from app import create_app

app = create_app('development')

ACCOUNTS = {
    'admin':    ('admin@dwellora.local',            'Admin@1234!'),
    'manager':  ('manager@dwellora.local',          'Manager@1234!'),
    'resident': ('carlos.reyes@dwellora.local',     'Resident@1234!'),
}

def get_csrf(c):
    page = c.get('/auth/login')
    m = re.search(b'name="csrf_token" value="([^"]+)"', page.data)
    return m.group(1).decode() if m else ''

def login(c, role):
    email, password = ACCOUNTS[role]
    token = get_csrf(c)
    r = c.post('/auth/login', data={
        'email': email, 'password': password, 'csrf_token': token,
    }, follow_redirects=True)
    return r.status_code == 200

def check(c, label, path):
    r = c.get(path, follow_redirects=False)
    status = r.status_code
    ok = status == 200
    icon = 'OK ' if ok else 'ERR'
    if status == 500:
        snippet = r.data[:300].decode('utf-8', errors='replace')
        print(f'  {icon} {label:50s} {status}')
        print(f'      500 detail: {snippet[:200]}')
    elif status == 404:
        print(f'  {icon} {label:50s} {status} 404-NOT-FOUND')
    elif status not in (200, 302, 301):
        print(f'  {icon} {label:50s} {status}')
    else:
        print(f'  {icon} {label:50s} {status}')
    return ok

errors = 0

with app.test_client() as c:
    print('\n=== ADMIN ===')
    login(c, 'admin')
    admin_pages = [
        ('Dashboard',           '/admin/dashboard'),
        ('User list',           '/admin/users'),
        ('Analytics',           '/admin/analytics'),
        ('Expiry alerts',       '/admin/expiry'),
        ('Bulk import',         '/admin/employees/import'),
        ('Employees',           '/employees'),
        ('Employee detail 1',   '/employees/1'),
    ]
    for label, path in admin_pages:
        if not check(c, label, path): errors += 1

with app.test_client() as c:
    print('\n=== MANAGER ===')
    login(c, 'manager')
    manager_pages = [
        ('Dashboard',             '/manager/dashboard'),
        ('Employees',             '/employees'),
        ('Employee detail 1',     '/employees/1'),
        ('Employee history 1',    '/employees/1/history'),
        ('Allocations',           '/allocations'),
        ('Allocation detail 1',   '/allocations/1'),
        ('Allocation requests',   '/allocation-requests'),
        ('Bed search',            '/beds/search'),
        ('Maintenance list',      '/maintenance'),
        ('Maintenance detail 1',  '/maintenance/1'),
        ('Billing list',          '/billing'),
        ('Billing detail 1',      '/billing/1'),
        ('Analytics',             '/manager/analytics'),
        ('Space Explorer',        '/explorer'),
        ('AI Assistant',          '/manager/assistant'),
        ('Forecast',              '/manager/forecast'),
        ('NL Search',             '/manager/search'),
        ('Notifications',         '/manager/notifications'),
        ('QR Codes',              '/maintenance/rooms/qr'),
    ]
    for label, path in manager_pages:
        if not check(c, label, path): errors += 1

with app.test_client() as c:
    print('\n=== RESIDENT ===')
    login(c, 'resident')
    resident_pages = [
        ('Dashboard',           '/resident/dashboard'),
        ('My allocation',       '/resident/my-allocation'),
        ('My requests',         '/resident/my-requests'),
        ('Bed search',          '/beds/search'),
        ('Maintenance list',    '/resident/maintenance'),
        ('Raise maintenance',   '/resident/maintenance/new'),
        ('Statements',          '/resident/statements'),
        ('Documents',           '/resident/documents'),
        ('Notifications',       '/resident/notifications'),
        ('Profile',             '/resident/profile'),
        ('Stay history',        '/resident/profile/history'),
    ]
    for label, path in resident_pages:
        if not check(c, label, path): errors += 1

print(f'\n{"="*60}')
print(f'Total errors: {errors}')
