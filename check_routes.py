"""Full end-to-end route and template health check."""
import requests, re, sys

BASE = 'http://localhost:5000'
s = requests.Session()

def login(email, password):
    page = s.get(f'{BASE}/auth/login')
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    token = csrf.group(1) if csrf else ''
    r = s.post(f'{BASE}/auth/login', data={
        'email': email, 'password': password, 'csrf_token': token,
    }, allow_redirects=True)
    return r.status_code == 200

def check(label, path, method='GET', json=None, expected=200):
    fn = s.get if method == 'GET' else s.post
    kw = {'allow_redirects': False}
    if json:
        kw['json'] = json
    r = fn(f'{BASE}{path}', **kw)
    status = r.status_code
    ok = status == expected
    # Check for template errors
    if status == 200:
        txt = r.text[:2000].lower()
        if 'jinja2' in txt or 'templatenotfound' in txt or 'templatesyntax' in txt:
            print(f'  TEMPLATE_ERR {label} ({path})')
            print('  ' + r.text[:300])
            return False
        if 'internal server error' in txt or 'traceback' in txt:
            print(f'  SERVER_ERR   {label} ({path})')
            return False
    icon = '✓' if ok else '✗'
    if not ok:
        print(f'  {icon} {label:50s} {status} (expected {expected})')
    else:
        print(f'  {icon} {label:50s} {status}')
    return ok

errors = 0

# =========================================================================== #
# ADMIN                                                                        #
# =========================================================================== #
print('\n=== ADMIN ===')
login('admin@dwellora.local', 'Admin@1234!')
pages_admin = [
    ('Dashboard',              '/admin/dashboard'),
    ('User list',              '/admin/users'),
    ('Analytics',              '/admin/analytics'),
    ('Expiry alerts',          '/admin/expiry'),
    ('Bulk import',            '/admin/employees/import'),
    ('Employees (admin)',      '/employees'),
]
for label, path in pages_admin:
    if not check(label, path): errors += 1

# =========================================================================== #
# MANAGER                                                                      #
# =========================================================================== #
print('\n=== MANAGER ===')
login('manager@dwellora.local', 'Manager@1234!')
pages_manager = [
    ('Dashboard',              '/manager/dashboard'),
    ('Employees',              '/employees'),
    ('Employee detail #1',     '/employees/1'),
    ('Employee history #1',    '/employees/1/history'),
    ('Allocations',            '/allocations'),
    ('Allocation detail #1',   '/allocations/1'),
    ('Allocation requests',    '/allocation-requests'),
    ('Bed search',             '/beds/search'),
    ('Maintenance list',       '/maintenance'),
    ('Maintenance detail #1',  '/maintenance/1'),
    ('Billing',                '/billing'),
    ('Billing detail #1',      '/billing/1'),
    ('Analytics',              '/manager/analytics'),
    ('Space Explorer',         '/explorer'),
    ('AI Assistant',           '/manager/assistant'),
    ('Forecast',               '/manager/forecast'),
    ('NL Search',              '/manager/search'),
    ('Notifications',          '/manager/notifications'),
    ('QR Codes',               '/maintenance/rooms/qr'),
]
for label, path in pages_manager:
    if not check(label, path): errors += 1

# API endpoints
print('\n=== MANAGER API ===')
apis_manager = [
    ('GET  Allocations',        '/api/allocations'),
    ('GET  Employees',          '/api/employees'),
    ('GET  Maintenance',        '/api/maintenance'),
    ('GET  Billing statements', '/api/billing/statements'),
    ('GET  Billing charges',    '/api/billing/charges'),
    ('GET  Expiry',             '/api/expiry'),
    ('GET  Notifications',      '/api/notifications'),
    ('GET  Notif count',        '/api/notifications/count'),
    ('GET  Analytics manager',  '/api/analytics/manager'),
    ('GET  Occupancy forecast', '/api/ai/occupancy-forecast'),
    ('GET  Chart occupancy',    '/api/analytics/charts/occupancy-by-building'),
    ('GET  Chart trends',       '/api/analytics/charts/monthly-trends'),
    ('GET  Hiring plans',       '/api/inventory/buildings'),
    ('GET  Rooms list',         '/api/inventory/rooms'),
    ('GET  Summary',            '/api/inventory/summary'),
    ('GET  Bed search',         '/api/beds/search?check_in=2025-06-01'),
    ('GET  Expiring contracts', '/api/employees/expiring/contracts'),
    ('GET  Departments meta',   '/api/employees/meta/departments'),
]
for label, path in apis_manager:
    if not check(label, path): errors += 1

# =========================================================================== #
# RESIDENT                                                                     #
# =========================================================================== #
print('\n=== RESIDENT ===')
login('carlos.reyes@dwellora.local', 'Resident@1234!')
pages_resident = [
    ('Dashboard',              '/resident/dashboard'),
    ('My allocation',          '/resident/my-allocation'),
    ('My requests',            '/resident/my-requests'),
    ('Bed search',             '/beds/search'),
    ('Maintenance list',       '/resident/maintenance'),
    ('Raise maintenance',      '/resident/maintenance/new'),
    ('Statements',             '/resident/statements'),
    ('Documents',              '/resident/documents'),
    ('Notifications',          '/resident/notifications'),
    ('Profile',                '/resident/profile'),
    ('Accommodation history',  '/resident/profile/history'),
]
for label, path in pages_resident:
    if not check(label, path): errors += 1

# API (resident-accessible)
print('\n=== RESIDENT API ===')
apis_resident = [
    ('GET  My notifications',   '/api/notifications'),
    ('GET  Unread count',       '/api/notifications/count'),
    ('GET  Resident stats',     '/api/analytics/resident'),
    ('GET  Bed search',         '/api/beds/search?check_in=2025-06-01'),
    ('GET  My requests',        '/api/allocation-requests'),
]
for label, path in apis_resident:
    if not check(label, path): errors += 1

print(f'\n{"="*60}')
print(f'Total issues: {errors}')
if errors == 0:
    print('All routes healthy!')
