"""
dwellora — Shared Flask extension instances.

All extensions are instantiated here without binding to an app so they can
be imported anywhere and later initialised via create_app().
"""

from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager
from flask_wtf import CSRFProtect

# SQLAlchemy ORM — the single source of truth for all database models
db = SQLAlchemy()

# Alembic-powered database migrations
migrate = Migrate()

# Rate limiter — protects sensitive endpoints (auth, AI, uploads)
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["500 per day", "100 per hour"],
    storage_uri="memory://",
)

# Authentication manager
login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Please sign in to access this page."
login_manager.login_message_category = "warning"
login_manager.session_protection = "strong"

# CSRF protection for all browser forms
csrf = CSRFProtect()
