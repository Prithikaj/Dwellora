# dwellora — Intelligent Employee Accommodation Management System

> **NectarIT Project 2** | Full-stack Flask + PostgreSQL application  
> Built across **23 phases** covering inventory, allocation, AI recommendations,
> natural-language search, occupancy forecasting, and an agentic AI assistant.

---

## Project Overview

dwellora automates the full lifecycle of employee accommodation — from property
inventory through bed allocation, maintenance, billing, document expiry, and
AI-powered decision support. It serves three roles: **Admin**, **Manager**, and
**Resident**.

---

## Problem Statement

Manual management of large employee housing portfolios leads to:
- Double bookings, vacant beds going unnoticed, and policy violations.
- Paper-based maintenance tracking with no audit trail.
- Missed visa/contract expiry renewals and manual billing errors.

dwellora solves this with real-time occupancy data, enforced business rules, and
AI assistance at every decision point.

---

## Architecture

```
┌────────────────────────────────────────────────┐
│  Flask Application (Python 3.11+)              │
│  ┌────────┐ ┌─────────┐ ┌──────────────────┐  │
│  │ Routes │ │Services │ │  AI Services     │  │
│  │        │ │  (biz   │ │  Groq + fallback │  │
│  │  REST  │ │  logic) │ │  recommendation  │  │
│  │  HTML  │ │         │ │  NL search       │  │
│  └────────┘ └────┬────┘ │  forecasting     │  │
│                  │       │  agentic ops     │  │
│            ┌─────▼────┐  └──────────────────┘  │
│            │ SQLAlchemy│                        │
│            │   ORM    │                        │
│            └─────┬────┘                        │
└──────────────────┼─────────────────────────────┘
                   │
            ┌──────▼──────┐
            │ PostgreSQL  │
            │  (22 tables) │
            └─────────────┘
```

**Technology stack:**

| Layer | Technology |
|-------|-----------|
| Framework | Flask 3.0, Werkzeug 3.0 |
| ORM / Migrations | SQLAlchemy 2.0, Flask-Migrate / Alembic |
| Database | PostgreSQL 14+ |
| Auth | Flask-Login, Argon2 password hashing |
| AI | Groq (llama3-8b-8192), deterministic fallback |
| Validation | Pydantic v2 |
| QR codes | qrcode[pil] + itsdangerous signed tokens |
| Excel import | openpyxl |
| Scheduling | APScheduler |
| Rate limiting | Flask-Limiter |
| CSRF | Flask-WTF |
| Frontend | Bootstrap 5.3, Bootstrap Icons, Chart.js 4, vanilla JS |

---

## Installation

### Option A — Docker Compose (recommended)

```bash
git clone https://github.com/Prithikaj/Dwellora.git
cd dwellora
cp .env.example .env          # review and edit if needed
docker-compose up --build
```

The app will be available at **http://localhost:5000**.  
Migrations and seed data run automatically on first start.

### Option B — Local Python

```bash
git clone https://github.com/Prithikaj/Dwellora.git
cd dwellora

python -m venv venv
# Windows:
venv\Scripts\activate
# macOS/Linux:
source venv/bin/activate

pip install -r requirements.txt

# Create PostgreSQL databases (adjust credentials in .env if needed)
createdb dwellora_db
createdb dwellora_test

cp .env.example .env
# Edit .env with your DATABASE_URL and SECRET_KEY

flask db upgrade          # run migrations
python seed/seed_data.py  # seed demo data
flask run                 # start development server
```

---

## Environment Variables

Copy `.env.example` to `.env` and configure:

| Variable | Description | Default |
|----------|-------------|---------|
| `SECRET_KEY` | Flask secret key | `change-me-in-production` |
| `DATABASE_URL` | PostgreSQL connection string | `postgresql://dwellora:dwellora_pass@localhost:5432/dwellora_db` |
| `TEST_DATABASE_URL` | Test database | `postgresql://dwellora:dwellora_pass@localhost:5432/dwellora_test` |
| `GROQ_API_KEY` | Groq API key (optional) | _(empty — AI degrades gracefully)_ |
| `GROQ_MODEL` | Groq model name | `llama3-8b-8192` |
| `SMS_PROVIDER` | SMS provider | `mock` |

> **No paid API credentials are required.** All AI features have
> deterministic fallbacks and work without a Groq key.

---

## Demo Accounts

Seeded automatically by `python seed/seed_data.py`:

| Role | Email | Password |
|------|-------|----------|
| Admin | `admin@dwellora.local` | `Admin@1234!` |
| Manager | `manager@dwellora.local` | `Manager@1234!` |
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

> Tests use a dedicated PostgreSQL database (`dwellora_test`).  
> No mocks are needed — all tests run against real PostgreSQL.

---

## Phase Summary

| Phase | Feature | Tests |
|-------|---------|-------|
| 4 | Property inventory (Building/Floor/Room/Bed) | 80 |
| 5 | Smart Space Explorer | 56 |
| 6 | Employee & resident management | 84 |
| 7–10 | Bed search, allocation, requests, inventory handover | 79 |
| 11 | Maintenance management | 50 |
| 12 | Billing & monthly statements | 50 |
| 13 | Role-based dashboards + Chart.js | 21 |
| 14 | AI bed recommendation engine | 33 |
| 15 | Natural-language search | 38 |
| 16 | 3-month occupancy forecast | 34 |
| 17 | Agentic operations assistant | 16 |
| 18 | Room QR codes | 11 |
| 19 | Excel bulk import | 14 |
| 20 | Document expiry alerts | 19 |
| 21 | Notification system | ~25 |
| 22 | UI/UX polish | CSS/templates |
| 23 | Security & QA | ~35 |

---

## Three AI Features (Mandatory)

### 1. Intelligent Bed Recommendation (`POST /api/ai/recommend-bed`)
Two-stage: hard eligibility filter (gender, building policy, overlap, contract) → preference
scoring (worksite, shift, department, budget, amenities). Never overrides a hard rule.
Optional Groq-enhanced explanation.

### 2. Natural-Language Search (`POST /api/ai/search`)
Groq AI extracts structured filters from plain English. Falls back to keyword extraction.
LLM never touches the database or generates SQL.

### 3. Occupancy Forecast (`GET /api/ai/occupancy-forecast`)
Deterministic 3-month projection using current allocations, hiring plans, contract expiry.
Clearly labelled assumptions. No invented data.

---

## Agentic Operations Assistant (`POST /api/agent`)

4 specialist agents, 18 approved tools. Groq generates a tool-call plan; fallback is
deterministic keyword routing. Consequential operations (allocate, adjust billing) require
explicit `approval_given: true`. Every session is logged to `AuditLog`.

---

## Security

- Argon2id password hashing
- Role-based access control on every endpoint
- Resident record isolation enforced at service layer
- CSRF protection (Flask-WTF) on all browser forms
- Rate limiting (Flask-Limiter) on auth and sensitive endpoints
- Parameterised SQLAlchemy queries (no raw SQL injection surface)
- File upload validation (type, size, extension)
- Signed QR tokens (itsdangerous HMAC) — room IDs never exposed raw
- Audit log on every significant action
- LLM tool call whitelist — 18 approved tools only, no SQL access

---

## API Documentation

All REST endpoints return JSON. Base URLs:

| Prefix | Module |
|--------|--------|
| `/api/inventory` | Building/Floor/Room/Bed CRUD |
| `/api/explorer` | Smart Space Explorer |
| `/api/employees` | Employee directory |
| `/api/allocations` | Allocation lifecycle |
| `/api/allocation-requests` | Resident requests |
| `/api/beds/search` | Vacant bed search |
| `/api/maintenance` | Maintenance requests |
| `/api/billing` | Charges and statements |
| `/api/analytics` | Dashboard stats + charts |
| `/api/ai` | Recommend, search, forecast, agent |
| `/api/notifications` | Notification centre |
| `/api/expiry` | Document expiry alerts |

---

## Known Limitations

- Real-time push notifications require WebSocket support (not implemented; polling/page refresh used).
- SMS integration is in mock mode — real providers require a Twilio or similar account.
- APScheduler expiry reminders require the application process to be running continuously; a cron job or Celery worker is recommended for production.
- The occupancy forecast is deterministic (date-based), not ML-based. Accuracy improves with complete hiring plan and contract data.
