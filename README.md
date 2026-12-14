# dwellora — Intelligent Employee Accommodation Management System

> **NectarIT Project 2** | Full-stack Flask + PostgreSQL application  
> Covering property inventory, bed allocation & room transfers, technician maintenance workflow, prorated billing & monthly statements, role-based portals, announcements with Gmail SMTP delivery, AI recommendations, natural-language search, occupancy forecasting, and an agentic AI + voice assistant.

---

## Project Overview

dwellora automates the full lifecycle of employee accommodation — from property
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
