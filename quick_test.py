import re, json
from app import create_app
app = create_app('development')
with app.test_client() as c:
    page = c.get('/auth/login')
    csrf = re.search(b'name="csrf_token" value="([^"]+)"', page.data)
    t = csrf.group(1).decode() if csrf else ''
    c.post('/auth/login', data={'email':'manager@dwellora.local','password':'Manager@1234!','csrf_token':t}, follow_redirects=True)
    
    # Test unallocated endpoint
    r = c.get('/api/employees/unallocated?search=&per_page=5')
    print('unallocated status:', r.status_code)
    d = json.loads(r.data)
    print('unallocated employees:', [(e['full_name'], e['employee_code']) for e in d.get('employees',[])])
    
    # Test pages load
    for path in ['/allocations', '/allocation-requests', '/maintenance', '/billing', '/beds/search']:
        r2 = c.get(path, follow_redirects=False)
        print(f'{path}: {r2.status_code}')
