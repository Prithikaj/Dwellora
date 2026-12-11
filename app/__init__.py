"""
dwellora — Intelligent Employee Accommodation Management System
Application Factory
"""

import logging
import sys
from logging.handlers import RotatingFileHandler

from flask import Flask, jsonify, render_template

from app.extensions import db, migrate, limiter
from app.config import config_map


def create_app(config_name: str = "development") -> Flask:
    """
    Create and configure the Flask application.

    Args:
        config_name: One of 'development', 'testing', 'production'.

    Returns:
        Configured Flask application instance.
    """
    app = Flask(
        __name__,
        template_folder="../templates",
        static_folder="../static",
    )

    # ------------------------------------------------------------------ #
    # Configuration                                                        #
    # ------------------------------------------------------------------ #
    cfg = config_map.get(config_name, config_map["development"])
    app.config.from_object(cfg)
    cfg.init_app(app)

    # ------------------------------------------------------------------ #
    # Extensions                                                           #
    # ------------------------------------------------------------------ #
    db.init_app(app)
    migrate.init_app(app, db)
    limiter.init_app(app)

    # ------------------------------------------------------------------ #
    # Logging                                                              #
    # ------------------------------------------------------------------ #
    _configure_logging(app)

    # ------------------------------------------------------------------ #
    # Models (must be imported before migrate so Alembic detects tables) #
    # ------------------------------------------------------------------ #
    _import_models()

    # ------------------------------------------------------------------ #
    # Blueprints                                                           #
    # ------------------------------------------------------------------ #
    _register_blueprints(app)

    # ------------------------------------------------------------------ #
    # Error handlers                                                       #
    # ------------------------------------------------------------------ #
    _register_error_handlers(app)

    app.logger.info("dwellora started in [%s] mode", config_name.upper())
    return app


# --------------------------------------------------------------------------- #
# Private helpers                                                              #
# --------------------------------------------------------------------------- #

def _configure_logging(app: Flask) -> None:
    """Set up console + rotating-file logging."""
    log_level = logging.DEBUG if app.config.get("DEBUG") else logging.INFO
    formatter = logging.Formatter(
        "[%(asctime)s] %(levelname)s in %(module)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(log_level)

    # Rotating file handler (10 MB × 5 backups)
    file_handler = RotatingFileHandler(
        "dwellora.log", maxBytes=10 * 1024 * 1024, backupCount=5
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(log_level)

    app.logger.setLevel(log_level)
    app.logger.addHandler(console_handler)
    app.logger.addHandler(file_handler)

    # Silence noisy Werkzeug request logs in production
    if not app.config.get("DEBUG"):
        logging.getLogger("werkzeug").setLevel(logging.WARNING)


def _register_blueprints(app: Flask) -> None:
    """Import and register all application blueprints."""
    from app.routes.main import main_bp
    from app.routes.health import health_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(health_bp)


def _import_models() -> None:
    """
    Import all models so Alembic can discover every table.
    Called once inside create_app after extensions are bound.
    """
    import app.models  # noqa: F401


def _register_error_handlers(app: Flask) -> None:
    """Register JSON + HTML error handlers for common HTTP errors."""

    def _wants_json() -> bool:
        from flask import request
        return request.path.startswith("/api/")

    @app.errorhandler(400)
    def bad_request(e):
        if _wants_json():
            return jsonify(error="Bad request", detail=str(e)), 400
        return render_template("errors/400.html", error=e), 400

    @app.errorhandler(403)
    def forbidden(e):
        if _wants_json():
            return jsonify(error="Forbidden", detail=str(e)), 403
        return render_template("errors/403.html", error=e), 403

    @app.errorhandler(404)
    def not_found(e):
        if _wants_json():
            return jsonify(error="Not found", detail=str(e)), 404
        return render_template("errors/404.html", error=e), 404

    @app.errorhandler(429)
    def too_many_requests(e):
        if _wants_json():
            return jsonify(error="Too many requests", detail=str(e)), 429
        return render_template("errors/429.html", error=e), 429

    @app.errorhandler(500)
    def internal_error(e):
        db.session.rollback()
        app.logger.exception("Unhandled server error: %s", e)
        if _wants_json():
            return jsonify(error="Internal server error"), 500
        return render_template("errors/500.html", error=e), 500
