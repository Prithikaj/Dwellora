"""
dwellora — Shared Flask extension instances.

All extensions are instantiated here without binding to an app so they can
be imported anywhere and later initialised via create_app().
"""

from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

# SQLAlchemy ORM — the single source of truth for all database models
db = SQLAlchemy()

# Alembic-powered database migrations
migrate = Migrate()

# Rate limiter — protects sensitive endpoints (auth, AI, uploads)
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["500 per day", "100 per hour"],
    storage_uri="memory://",   # swap to Redis in production
)
