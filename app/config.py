"""
dwellora — Configuration classes.

Loads all sensitive values from environment variables.
Never hardcode secrets.
"""

import os
from datetime import timedelta
from pathlib import Path

# Root of the repository (dwellora/)
BASE_DIR = Path(__file__).resolve().parent.parent

try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env", override=False)
except ImportError:
    pass


class BaseConfig:
    """Shared settings for every environment."""

    # ------------------------------------------------------------------ #
    # Flask core                                                           #
    # ------------------------------------------------------------------ #
    SECRET_KEY: str = os.environ.get("SECRET_KEY", "change-me-in-production")
    WTF_CSRF_ENABLED: bool = True
    PERMANENT_SESSION_LIFETIME: timedelta = timedelta(hours=8)
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SAMESITE: str = "Lax"
    REMEMBER_COOKIE_HTTPONLY: bool = True
    REMEMBER_COOKIE_SAMESITE: str = "Lax"

    # ------------------------------------------------------------------ #
    # SQLAlchemy                                                           #
    # ------------------------------------------------------------------ #
    SQLALCHEMY_DATABASE_URI: str = os.environ.get(
        "DATABASE_URL",
        "postgresql://dwellora:dwellora_pass@localhost:5432/dwellora_db",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS: bool = False
    SQLALCHEMY_ENGINE_OPTIONS: dict = {
        "pool_pre_ping": True,          # detect stale connections
        "pool_recycle": 300,            # recycle connections every 5 min
        "pool_size": 10,
        "max_overflow": 20,
    }

    # ------------------------------------------------------------------ #
    # Upload paths                                                         #
    # ------------------------------------------------------------------ #
    UPLOAD_FOLDER: Path = BASE_DIR / "static" / "uploads"
    MAX_CONTENT_LENGTH: int = 10 * 1024 * 1024   # 10 MB

    # ------------------------------------------------------------------ #
    # Pagination                                                           #
    # ------------------------------------------------------------------ #
    ITEMS_PER_PAGE: int = 20

    # ------------------------------------------------------------------ #
    # AI — Groq                                                            #
    # ------------------------------------------------------------------ #
    GROQ_API_KEY: str = os.environ.get("GROQ_API_KEY", "")
    GROQ_MODEL: str = os.environ.get("GROQ_MODEL", "llama3-8b-8192")
    GROQ_TIMEOUT: int = 30

    # ------------------------------------------------------------------ #
    # Logging                                                              #
    # ------------------------------------------------------------------ #
    LOG_LEVEL: str = os.environ.get("LOG_LEVEL", "INFO")

    @staticmethod
    def init_app(app) -> None:
        """Hook for environment-specific post-init work."""
        pass


class DevelopmentConfig(BaseConfig):
    """Local development — verbose, no HTTPS enforcement."""

    DEBUG: bool = True
    TESTING: bool = False
    LOG_LEVEL: str = "DEBUG"

    # Easier to spot SQL queries during development
    SQLALCHEMY_ECHO: bool = os.environ.get("SQL_ECHO", "false").lower() == "true"

    @staticmethod
    def init_app(app) -> None:
        BaseConfig.init_app(app)


class TestingConfig(BaseConfig):
    """CI / Pytest — in-memory or dedicated test database."""

    DEBUG: bool = False
    TESTING: bool = True
    WTF_CSRF_ENABLED: bool = False   # simplifies form tests

    SQLALCHEMY_DATABASE_URI: str = os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql://dwellora:dwellora_pass@localhost:5432/dwellora_test",
    )

    # Keep rate limiter from interfering with tests
    RATELIMIT_ENABLED: bool = False
    RATELIMIT_STORAGE_URI: str = "memory://"

    # Relax session protection so test clients don't share session state
    SESSION_PROTECTION: str = "basic"

    @staticmethod
    def init_app(app) -> None:
        BaseConfig.init_app(app)


class ProductionConfig(BaseConfig):
    """Production — strict, secure, silent."""

    DEBUG: bool = False
    TESTING: bool = False
    LOG_LEVEL: str = "WARNING"

    # Enforce HTTPS cookies in production
    SESSION_COOKIE_SECURE: bool = True
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SAMESITE: str = "Lax"

    REMEMBER_COOKIE_SECURE: bool = True
    REMEMBER_COOKIE_HTTPONLY: bool = True

    @staticmethod
    def init_app(app) -> None:
        BaseConfig.init_app(app)
        # Validate that the secret key has been overridden
        if app.config["SECRET_KEY"] == "change-me-in-production":
            raise RuntimeError(
                "SECRET_KEY must be set to a strong random value in production."
            )


# ------------------------------------------------------------------ #
# Config registry                                                     #
# ------------------------------------------------------------------ #
config_map: dict = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
    "default": DevelopmentConfig,
}
