# dwellora
### Intelligent Employee Accommodation Management System
> **Smart Accommodation. Seamless Operations. Intelligent Decisions.**

---

## Overview

dwellora is an enterprise-grade platform for managing employee accommodation.
It covers building and room management, resident allocation, check-in/out,
inventory handover, maintenance, rent calculations, and AI-powered features
including explainable bed recommendations, natural-language search and
three-month occupancy forecasting.

---

## Quick Start (Local Development)

### Prerequisites
- Python 3.11+
- PostgreSQL 15+ (or Docker)
- Git

### 1 — Clone and set up the environment

```powershell
# Clone
git clone <repo-url>
cd dwellora

# Create and activate virtual environment
python -m venv venv
.\venv\Scripts\Activate.ps1

# Install dependencies
pip install -r requirements.txt
```

### 2 — Configure environment

```powershell
Copy-Item .env.example .env
# Edit .env with your database URL and secret key
notepad .env
```

### 3 — Set up PostgreSQL

```powershell
# Using Docker (recommended for dev)
docker compose up db -d

# Or create the database manually in psql:
# CREATE USER dwellora WITH PASSWORD 'dwellora_pass';
# CREATE DATABASE dwellora_db OWNER dwellora;
```

### 4 — Run the application

```powershell
$env:FLASK_ENV = "development"
python run.py
```

Open http://localhost:5000 in your browser.

### 5 — Run tests

```powershell
pytest tests/ -v
```

---

## Docker (Full Stack)

```powershell
# Build and start all services
docker compose up --build

# Stop
docker compose down

# Stop and remove volumes
docker compose down -v
```

---

## Project Structure

```
dwellora/
├── app/
│   ├── __init__.py        # Application factory
│   ├── extensions.py      # Shared extension instances
│   ├── config.py          # Dev / Test / Production configs
│   ├── models/            # SQLAlchemy ORM models
│   ├── routes/            # Flask blueprints (page + API)
│   ├── services/          # Business logic
│   ├── schemas/           # Pydantic validation
│   └── agents/            # AI agents
├── templates/             # Jinja2 HTML templates
├── static/                # CSS, JS, images, uploads
├── utils/                 # Shared helpers
├── migrations/            # Alembic migration files
├── seed/                  # Database seed scripts
├── tests/                 # Pytest test suite
├── run.py                 # Application entry point
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── README.md
```

---

## Portals

| Portal | Role | Path |
|--------|------|------|
| Admin | System administrator | `/admin/` |
| Accommodation Manager | Property operations | `/manager/` |
| Resident | Employee self-service | `/resident/` |

---

## AI Features

1. **Explainable Bed Recommendation** — Rule-based engine with Groq LLM narrative
2. **Natural-Language Accommodation Search** — Parse free-text queries into structured filters
3. **Occupancy Forecasting** — 3-month projection using contract end dates

---

## Technology Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.11, Flask, SQLAlchemy, Flask-Migrate |
| Database | PostgreSQL 16 |
| Frontend | HTML5, Bootstrap 5, Vanilla JS, Chart.js, Jinja2 |
| AI | Groq API, Pandas, Scikit-learn |
| Security | Argon2, Flask-Login, Flask-WTF, Flask-Limiter |
| Infrastructure | Docker, Docker Compose |

---

## License

Proprietary — NectarIT internal use only.
