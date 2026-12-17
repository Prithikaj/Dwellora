# Dwellora — Intelligent Employee Accommodation Management System

> **NectarIT Project** | Full-stack Flask + PostgreSQL application  
> Covering property inventory, bed allocation & room transfers, technician maintenance workflow, prorated billing & monthly statements, role-based portals, announcements with Gmail SMTP delivery, AI recommendations, natural-language search, occupancy forecasting, and an agentic AI + voice assistant.

**Live Production Demo:** [Welcome to dwellora | Smart Accommodation](https://dwellora-demo.duckdns.org/) *(Deployed on AWS EC2 with Docker, Gunicorn, Nginx, PostgreSQL, and Let's Encrypt HTTPS)*

---

## Project Overview

Dwellora automates the full lifecycle of employee accommodation — from property
inventory through bed allocation, room transfers, check-in/check-out handovers,
maintenance, billing, document expiry alerts, organization announcements, and
AI-powered decision support. It serves three strictly separated RBAC roles:
**Admin**, **Accommodation Manager**, and **Resident**.

---

## Problem Statement

Manual management of large employee housing portfolios leads to:
- Double bookings, vacant beds going unnoticed, and policy violations.
- Paper-based maintenance tracking with no technician assignment or audit trail.
- Missed visa/contract expiry renewals and manual prorated billing errors.

dwellora solves this with real-time occupancy data, enforced business rules,
building-scoped permissions, automated alerts, and AI assistance at every decision point.

---

## End-to-End Workflow

Dwellora connects HR onboarding, accommodation operations, resident self-service, maintenance, and monthly billing into one continuous lifecycle:

```mermaid
flowchart LR
    A["1. Admin Setup (Buildings, Rooms, Beds & Policies)"] --> B["2. Employee Onboarding (Single or Excel Bulk Import)"]
    B --> C["3. Smart Bed Search & Recommendation (Hard Rules + Scoring)"]
    C --> D["4. Allocation & Check-In (GiST Overlap Guard + Inventory Handover)"]
    D --> E["5. Resident Self-Service (Room QR & Voice Maintenance)"]
    E --> F["6. Technician Assignment & Resolution (Audit Trail)"]
    D --> G["7. Prorated Billing & Monthly Statements (Automated Calculation)"]
    B --> H["8. Expiry Alerts, Announcements & 3-Month Forecast"]
```

1. **Property & Access Setup (Admin):** Admin configures Buildings, Floors, Rooms, Beds, gender/building policies, and assigns Accommodation Managers to specific buildings (`manager_buildings`).
2. **Employee Onboarding (Admin / HR):** Employees are added individually or via Excel Bulk Import (`openpyxl`) along with visa, ID, and contract dates.
3. **Intelligent Bed Discovery & Allocation (Manager / Resident):**
   - Residents can browse eligible beds and submit a bed/transfer request (with optional **Voice Input** notes).
   - Managers use **Space Explorer**, **AI Natural-Language Search**, or the **Two-Stage Recommendation Engine** (hard policy filters + soft preference scoring) to allocate a bed.
   - PostgreSQL enforces an `EXCLUDE USING gist` date-range constraint so two active allocations can never double-book the same bed.
4. **Check-In & Inventory Handover (Manager):** At check-in, bed status updates atomically and issued items (keys, mattress, linen) are recorded in `inventory_handovers` with condition tracking.
5. **Maintenance via Signed Room QR & Voice Dictation (Resident → Manager → Technician):**
   - Residents raise tickets directly from their portal or by scanning a room's **HMAC-signed QR code** (`/maintenance/room?token=...`).
   - Using the **Web Speech API** over HTTPS, residents can dictate the complaint description and speak the priority (`Low`, `Medium`, `High`, `Urgent`), attach photos, and receive AI category/priority suggestions.
   - Managers assign technicians from the directory and track resolution history.
6. **Prorated Billing, Expiry Alerts & Forecasting (Automated + Manager):**
   - Monthly charges automatically prorate mid-month check-ins, check-outs, and transfers using exact calendar days and `Decimal` arithmetic, generating monthly statements.
   - APScheduler checks upcoming visa, ID, and contract expiries (`30 / 15 / 7 / 0` days) with deduplicated reminders, while the **3-Month Occupancy Forecast** combines active allocations, checkouts, and hiring plans.

---

## Application Screenshots

> Captured from the live AWS deployment at **[Welcome to dwellora | Smart Accommodation](https://dwellora-demo.duckdns.org/)**.

### 1. Landing Page & Operations Overview
![Dwellora Landing Page](docs/screenshots/landing.png)

### 2. Admin System Analytics (Chart.js)
![Admin System Analytics](docs/screenshots/admin-analytics.png)

### 3. Manager Dashboard
![Manager Dashboard](docs/screenshots/manager-dashboard.png)

### 4. Smart Space Explorer (Building → Floor → Room → Bed)
![Smart Space Explorer](docs/screenshots/space-explorer.png)

### 5. AI Operations Assistant (Specialist Agents & Tool Execution)
![AI Operations Assistant](docs/screenshots/ai-assistant.png)

### 6. Resident Portal — Voice-Enabled Maintenance Request
![Resident Voice-Enabled Maintenance Request](docs/screenshots/voice-maintenance.png)

### 7. Resident Portal — Monthly Statements & Prorated Charges
![Resident Monthly Statements](docs/screenshots/resident-statements.png)

---

## Architecture

```
┌────────────────────────────────────────────────┐
│  Flask Application (Python 3.11+)              │
│  ┌────────┐ ┌─────────┐ ┌──────────────────┐  │
│  │ Routes │ │Services │ │  AI & Comms      │  │
│  │        │ │  (biz   │ │  Groq + fallback │  │
│  │  REST  │ │  logic) │ │  recommendation  │  │
│  │  HTML  │ │         │ │  NL search       │  │
│  └────────┘ └────┬────┘ │  forecasting     │  │
│                  │       │  agentic ops     │  │
│            ┌─────▼────┐  │  Gmail SMTP      │  │
│            │SQLAlchemy│  └──────────────────┘  │
│            │   ORM    │                        │
│            └─────┬────┘                        │
└──────────────────┼─────────────────────────────┘
                   │
            ┌──────▼──────┐
            │ PostgreSQL  │
            │ (25 tables) │
            └─────────────┘
```

**Technology stack:**

| Layer | Technology |
|-------|-----------|
| Framework | Flask 3.0, Werkzeug 3.0 |
| ORM / Migrations | SQLAlchemy 2.0, Flask-Migrate / Alembic |
| Database | PostgreSQL 14+ (Docker image: `postgres:16-alpine`) |
| Auth | Flask-Login, Argon2 password hashing |
| AI | Groq (`llama3-8b-8192`), deterministic fallback |
| Email Notifications | Python `smtplib` (Gmail SMTP over STARTTLS + App Password) |
| Validation | Pydantic v2 |
| QR codes | `qrcode[pil]` + `itsdangerous` signed tokens |
| Excel import | `openpyxl` |
| Scheduling | APScheduler |
| Rate limiting | Flask-Limiter |
| CSRF | Flask-WTF |
| Frontend | Bootstrap 5.3, Bootstrap Icons, Chart.js 4, vanilla JS, Web Speech API |

---

## Database ER Diagram

Dwellora uses **25 normalized PostgreSQL tables** managed via SQLAlchemy 2.0 and Alembic migrations, including a database-level `EXCLUDE USING gist` constraint (`btree_gist`) on `allocations` to prevent overlapping active bed bookings.

```mermaid
erDiagram
    users ||--o| employees : "1:1 HR profile"
    users ||--o{ manager_buildings : "assigned scope"
    users ||--o{ notifications : "receives"
    users ||--o{ announcements : "creates"
    users ||--o{ announcement_receipts : "reads/acks"
    users ||--o{ audit_logs : "performs"

    buildings ||--o{ building_policies : "enforces"
    buildings ||--o{ floors : "contains"
    buildings ||--o{ manager_buildings : "managed via"
    buildings ||--o{ hiring_plans : "targets"
    buildings ||--o{ rent_configurations : "pricing override"

    floors ||--o{ rooms : "contains"
    rooms ||--o{ beds : "contains"
    rooms ||--o{ maintenance_requests : "linked to"

    employees ||--o{ allocation_requests : "submits"
    employees ||--o{ allocations : "holds"
    employees ||--o{ allocation_history : "tracked in"
    employees ||--o{ inventory_handovers : "receives items"
    employees ||--o{ maintenance_requests : "reports"
    employees ||--o{ monthly_charges : "billed"
    employees ||--o{ statements : "issued"
    employees ||--o{ documents : "owns"

    beds ||--o{ allocation_requests : "requested"
    beds ||--o{ allocations : "assigned"

    allocations ||--o{ allocation_history : "audits"
    allocations ||--o{ inventory_handovers : "handover items"
    allocations ||--o{ monthly_charges : "generates"

    maintenance_requests ||--o{ maintenance_assignments : "assigned to"
    maintenance_requests ||--o{ maintenance_history : "status trail"
    technicians ||--o{ maintenance_assignments : "executes"

    announcements ||--o{ announcement_receipts : "tracks"
    notifications ||--o| announcement_receipts : "links"

    users {
        int id PK
        string full_name
        string email UK
        string password_hash
        string role
        bool is_active
        bool can_announce
    }
    employees {
        int id PK
        int user_id FK
        string employee_code UK
        string gender
        string department
        string worksite
        string shift_timing
        date contract_end_date
        date visa_expiry_date
    }
    buildings {
        int id PK
        string building_name UK
        string building_code UK
        string worksite
        string gender_policy
        bool is_active
    }
    building_policies {
        int id PK
        int building_id FK
        string policy_key
        string policy_value
    }
    manager_buildings {
        int id PK
        int user_id FK
        int building_id FK
    }
    floors {
        int id PK
        int building_id FK
        int floor_number
        string floor_name
    }
    rooms {
        int id PK
        int floor_id FK
        string room_number
        string room_type
        int capacity
        string gender_eligibility
        decimal monthly_rent
        string status
    }
    beds {
        int id PK
        int room_id FK
        string bed_number
        string status
    }
    allocation_requests {
        int id PK
        int employee_id FK
        int preferred_building_id FK
        int requested_bed_id FK
        int manager_id FK
        date requested_check_in
        string status
    }
    allocations {
        int id PK
        int employee_id FK
        int bed_id FK
        int approved_by FK
        date check_in_date
        date check_out_date
        string status
    }
    allocation_history {
        int id PK
        int allocation_id FK
        int employee_id FK
        int changed_by FK
        string old_status
        string new_status
    }
    inventory_handovers {
        int id PK
        int allocation_id FK
        int employee_id FK
        string item_name
        int quantity
        string condition_at_handover
        string condition_at_return
    }
    technicians {
        int id PK
        string full_name
        string speciality
        string availability_status
        bool is_active
    }
    maintenance_requests {
        int id PK
        int employee_id FK
        int room_id FK
        string category
        string priority
        string status
        string image_path
    }
    maintenance_assignments {
        int id PK
        int request_id FK
        int technician_id FK
        int assigned_by_id FK
        string status
    }
    maintenance_history {
        int id PK
        int request_id FK
        int changed_by_id FK
        string old_status
        string new_status
    }
    rent_configurations {
        int id PK
        int building_id FK
        string room_type
        decimal monthly_rate
        date effective_from
    }
    monthly_charges {
        int id PK
        int employee_id FK
        int allocation_id FK
        smallint billing_year
        smallint billing_month
        decimal base_rent
        decimal total_amount
    }
    statements {
        int id PK
        int employee_id FK
        smallint billing_year
        smallint billing_month
        decimal net_payable
        string status
    }
    hiring_plans {
        int id PK
        int building_id FK
        int created_by_id FK
        int expected_headcount
        date expected_joining_date
        string status
    }
    documents {
        int id PK
        int employee_id FK
        int verified_by_id FK
        string document_type
        date expiry_date
        string verification_status
    }
    announcements {
        int id PK
        int created_by_id FK
        int target_building_id FK
        string title
        string target_audience
        string priority
    }
    announcement_receipts {
        int id PK
        int announcement_id FK
        int user_id FK
        int notification_id FK
        bool is_read
        bool is_acknowledged
    }
    notifications {
        int id PK
        int user_id FK
        string title
        string notif_type
        bool is_read
    }
    audit_logs {
        int id PK
        int user_id FK
        string entity_type
        int entity_id
        string action
        text changes
    }
```

---

## Production Deployment

Dwellora supports containerized deployment on an Ubuntu EC2 instance.

**Live URL:** [https://dwellora-demo.duckdns.org/](https://dwellora-demo.duckdns.org/)

Deployment architecture:
- AWS EC2 (Ubuntu 24.04)
- Docker Engine and Docker Compose
- Flask application served through Gunicorn (1 worker, 2 threads on internal port `5000`)
- Nginx reverse proxy (ports `80` / `443` on host, proxying to `127.0.0.1:5000`)
- PostgreSQL container (`postgres:16-alpine`) with persistent named Docker volume + persistent uploads volume
- Custom DuckDNS domain (`dwellora-demo.duckdns.org`) and HTTPS using Let's Encrypt (`certbot` + `python3-certbot-nginx`)

```mermaid
flowchart LR
    U["User Browser (HTTPS :443)"] --> SG["AWS Security Group (80, 443, restricted 22)"]
    SG --> N["Nginx Reverse Proxy (TLS Termination + HTTP->HTTPS Redirect)"]
    N --> G["Gunicorn WSGI Server (Docker web container :5000)"]
    G --> F["Flask App (Routes, Services, AI/Agents)"]
    F --> PG["PostgreSQL 16 Container (Internal :5432 + Named Volume)"]
```

### Production Highlights
- **Network Isolation:** PostgreSQL (`5432`) and Gunicorn (`5000`) are kept private inside the instance/Docker network; all external traffic enters solely through Nginx over HTTPS.
- **Automated Startup:** Container startup automatically executes `flask db upgrade` (Alembic migrations) and seeds demo accounts when the database is empty, guarded by PostgreSQL and `/health` healthchecks.
- **HTTPS for Voice Features:** Serving over Let's Encrypt HTTPS enables browser secure-context permissions required by the **Web Speech API** microphone dictation on resident maintenance and request forms.
- **Security Hardening:** Production mode enforces `SESSION_COOKIE_SECURE=True`, `HttpOnly` and `SameSite=Lax` cookies, non-root container execution (`dwellora` user in multi-stage `Dockerfile`), Argon2id password hashing, CSRF protection, and rate limiting.

---

## Installation

### Option A — Docker Compose (recommended)

```bash
git clone https://github.com/Prithikaj/Dwellora.git
cd Dwellora
cp .env.example .env          # review and edit if needed
docker compose up --build
```

The app will be available at **http://localhost:5000**.  
Database migrations (`flask db upgrade`) and initial demo seed data run automatically on first container start.

### Option B — Local Python

```bash
git clone https://github.com/Prithikaj/Dwellora.git
cd Dwellora

python -m venv venv
# Windows (PowerShell):
.\venv\Scripts\Activate.ps1
# macOS/Linux:
source venv/bin/activate

pip install -r requirements.txt

# Create PostgreSQL databases (adjust credentials in .env if needed)
createdb dwellora_db
createdb dwellora_test

cp .env.example .env
# Edit .env with your DATABASE_URL and SECRET_KEY

# Windows (PowerShell): $env:FLASK_APP="run.py"
# macOS/Linux: export FLASK_APP=run.py
flask db upgrade          # run migrations
python seed/seed_data.py  # seed demo data
python run.py             # start development server on http://localhost:5000
```

---

## Environment Variables

Copy `.env.example` to `.env` and configure:

| Variable | Description | Default in `.env.example` |
|----------|-------------|---------------------------|
| `SECRET_KEY` | Flask session/CSRF secret key | `change-me-to-a-long-random-string-in-production` |
| `FLASK_ENV` | `development`, `testing`, or `production` | `development` |
| `DATABASE_URL` | PostgreSQL connection string | `postgresql://dwellora:dwellora_pass@localhost:5432/dwellora_db` |
| `TEST_DATABASE_URL` | Dedicated PostgreSQL test database | `postgresql://dwellora:dwellora_pass@localhost:5432/dwellora_test` |
| `GROQ_API_KEY` | Groq API key (optional) | _(empty — AI uses deterministic fallbacks)_ |
| `GROQ_MODEL` | Groq model name | `llama3-8b-8192` |
| `EMAIL_PROVIDER` | Email delivery mode (`gmail` or `mock`) | `mock` |
| `SMTP_HOST` | Gmail SMTP server host | `smtp.gmail.com` |
| `SMTP_PORT` | Gmail SMTP STARTTLS port | `587` |
| `SMTP_USER` | Sender Gmail address (required when `EMAIL_PROVIDER=gmail`) | _(empty)_ |
| `SMTP_APP_PASSWORD` | 16-char Google App Password (with 2-Step Verification enabled) | _(empty)_ |
| `SMTP_FROM_NAME` | Display sender name in emails | `dwellora Accommodation Team` |
| `LOG_LEVEL` | Application log level | `INFO` |
| `PORT` | HTTP server port | `5000` |

> **No paid API credentials are required.** All AI features have deterministic fallbacks and work without a Groq key, and announcements always deliver in-app even when `EMAIL_PROVIDER=mock`. To send real emails, set `EMAIL_PROVIDER=gmail` with a Gmail address and Google App Password.

---

## Demo Accounts

Seeded automatically by `python seed/seed_data.py`:

| Role | Email | Password |
|------|-------|----------|
| Admin | `admin@dwellora.local` | `Admin@1234!` |
| Accommodation Manager | `manager@dwellora.local` | `Manager@1234!` |
| Resident | `carlos.reyes@dwellora.local` | `Resident@1234!` |

---

## Running Tests

```bash
# All tests
pytest

# Single module
pytest tests/test_inventory.py -v

# With coverage (requires pytest-cov)
pytest --cov=app --cov-report=term-missing
```

> Tests run against the dedicated PostgreSQL database (`TEST_DATABASE_URL` / `dwellora_test`). Make sure migrations are applied to `dwellora_test` before running `pytest` after schema changes.

---

## Test Suite Breakdown (778 Tests Collected)

| Test File | Coverage Area | Collected Tests |
|-----------|--------------|-----------------|
| `tests/test_inventory.py` | Property inventory (Building/Floor/Room/Bed & policies) | 80 |
| `tests/test_explorer.py` | Smart Space Explorer drill-down & filters | 56 |
| `tests/test_employees.py` | Employee & resident directory, filters, history | 84 |
| `tests/test_allocation.py` | Bed search, allocations, transfers, requests, inventory handovers | 82 |
| `tests/test_maintenance.py` | Maintenance workflow, technician directory, duplicate guards | 48 |
| `tests/test_billing.py` | Prorated rent charges, adjustments, monthly statements | 57 |
| `tests/test_analytics.py` | Role-based dashboards, Chart.js series, AI recommendation API | 54 |
| `tests/test_nl_forecast.py` | Natural-language bed search & 3-month occupancy forecast | 72 |
| `tests/test_phases_17_20.py` | Agentic AI assistant, room QR codes, Excel import, expiry alerts | 60 |
| `tests/test_notification.py` | Notifications, announcements, read/ack tracking, Gmail SMTP | 26 |
| `tests/test_auth.py` | Authentication, sessions, roles, password hashing | 67 |
| `tests/test_security.py` | RBAC boundaries, building scoping, IDOR & CSRF protection | 48 |
| `tests/test_models.py` | Database models & schema constraints | 32 |
| `tests/test_health.py` | Health endpoint & application boot checks | 12 |

---

## Three AI Features

### 1. Intelligent Bed Recommendation (`POST /api/ai/recommend-bed`)
Two-stage: hard eligibility filter (gender, building policy, date overlap, contract dates) → preference scoring (worksite, shift, department, budget, amenities). Never overrides a hard rule. Optional Groq-enhanced explanation.

### 2. Natural-Language Search (`POST /api/ai/search`)
Groq AI extracts structured filters from plain English. Falls back to keyword extraction. LLM never touches the database or generates SQL.

### 3. Occupancy Forecast (`GET /api/ai/occupancy-forecast`)
Deterministic 3-month projection using current allocations, hiring plans, and contract end dates. Clearly labelled assumptions; no invented data.

---

## Agentic Operations & Voice Assistant (`POST /api/agent`)

4 specialist agents, 18 approved tools. Groq generates a tool-call plan; fallback is deterministic keyword routing. Consequential operations (allocate, adjust billing) require explicit `approval_given: true`. Every session is logged to `AuditLog`. Browser portals also include a **Voice Go** assistant for hands-free navigation and voice-assisted maintenance category/priority entry.

---

## Security & Role-Based Access Control

- Argon2id password hashing and HTTP-only session cookies
- Strict backend RBAC across **Admin**, **Accommodation Manager** (building-scoped via `manager_buildings`), and **Resident** (strict record ownership isolation)
- Backend-enforced registration (`RESIDENT` only) and Admin-only account/role management
- Safe building deactivation instead of destructive deletion when history exists
- CSRF protection (Flask-WTF) on browser forms and API endpoints
- Rate limiting (Flask-Limiter) on auth and sensitive endpoints
- Parameterised SQLAlchemy queries (no raw SQL injection surface)
- File upload validation (type, size, extension)
- Signed QR tokens (`itsdangerous` HMAC) — room IDs never exposed raw
- Audit logging (`AuditLog`) for account changes, allocations, billing adjustments, and sensitive actions
- LLM tool-call whitelist — 18 approved tools only, no direct SQL access

---

## API Documentation

All REST endpoints return JSON:

| Prefix | Module |
|--------|--------|
| `/api/inventory` | Building / Floor / Room / Bed CRUD & policies |
| `/api/explorer` | Smart Space Explorer drill-down |
| `/api/employees` | Employee directory & Excel bulk import (`/api/employees/import/...`) |
| `/api/allocations`, `/api/allocation-requests`, `/api/beds/search`, `/api/inventory` | Allocations, room transfers, resident requests & handovers |
| `/api/maintenance`, `/api/technicians`, `/api/rooms/<id>/qr.{png,svg}` | Maintenance lifecycle, technician directory & room QR codes |
| `/api/billing` | Rent configuration, prorated charges & monthly statements |
| `/api/analytics` | Dashboard stats & Chart.js series |
| `/api/ai`, `/api/agent` | Recommend, NL search, forecast & agentic assistant |
| `/api/notifications`, `/api/announcements` | Notification centre, targeted announcements & read/ack tracking |
| `/api/expiry` | Document & visa expiry alerts |

---

## Known Limitations

- Real-time browser push updates are not WebSocket-based; in-app notifications update via polling/page refresh.
- Email notifications require valid Gmail SMTP credentials (`EMAIL_PROVIDER=gmail`, `SMTP_USER`, `SMTP_APP_PASSWORD`) in `.env`; SMS delivery (`send_sms`) remains in mock-logging mode.
- APScheduler expiry reminders require the application process to stay running continuously; use a cron job or dedicated worker in production.
- The occupancy forecast is deterministic (date- and rule-based), not ML-trained; accuracy improves with complete hiring plan and contract data.
