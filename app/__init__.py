"""
dwellora — Intelligent Employee Accommodation Management System
Application Factory
"""

import logging
import sys
from logging.handlers import RotatingFileHandler

from flask import Flask, jsonify, render_template, redirect, url_for

from app.extensions import db, migrate, limiter, login_manager, csrf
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
    login_manager.init_app(app)
    csrf.init_app(app)

    # ------------------------------------------------------------------ #
    # Logging                                                              #
    # ------------------------------------------------------------------ #
    _configure_logging(app)

    # ------------------------------------------------------------------ #
    # Models (must be imported before migrate so Alembic detects tables)  #
    # ------------------------------------------------------------------ #
    _import_models()

    # ------------------------------------------------------------------ #
    # Login manager user loader                                            #
    # ------------------------------------------------------------------ #
    _register_login_manager(app)

    # ------------------------------------------------------------------ #
    # Blueprints                                                           #
    # ------------------------------------------------------------------ #
    _register_blueprints(app)

    # ------------------------------------------------------------------ #
    # Exempt all /api/* routes from CSRF                                  #
    # (they are protected by Flask-Login session auth, not form tokens)   #
    # ------------------------------------------------------------------ #
    _exempt_api_from_csrf(app)

    # ------------------------------------------------------------------ #
    # Error handlers & CLI commands                                        #
    # ------------------------------------------------------------------ #
    _register_error_handlers(app)
    _register_cli_commands(app)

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

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(log_level)

    file_handler = RotatingFileHandler(
        "dwellora.log", maxBytes=10 * 1024 * 1024, backupCount=5
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(log_level)

    app.logger.setLevel(log_level)
    app.logger.addHandler(console_handler)
    app.logger.addHandler(file_handler)

    if not app.config.get("DEBUG"):
        logging.getLogger("werkzeug").setLevel(logging.WARNING)


def _import_models() -> None:
    """Import all models so Alembic can discover every table."""
    import app.models  # noqa: F401


def _register_login_manager(app: Flask) -> None:
    """Register the Flask-Login user loader callback."""
    from app.models.user import User

    # In testing, relax session protection to prevent cross-client bleed
    if app.config.get("TESTING"):
        login_manager.session_protection = "basic"

    @login_manager.user_loader
    def load_user(user_id: str):
        try:
            user = db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None
        if user is None or not user.is_active:
            return None
        return user

    @login_manager.unauthorized_handler
    def unauthorized():
        from flask import request, flash
        if request.path.startswith("/api/"):
            return jsonify(error="Authentication required"), 401
        flash("Please sign in to access this page.", "warning")
        return redirect(url_for("auth.login", next=request.path))


def _register_blueprints(app: Flask) -> None:
    """Import and register all application blueprints."""
    from app.routes.main import main_bp
    from app.routes.health import health_bp
    from app.routes.auth import auth_bp
    from app.routes.admin import admin_bp
    from app.routes.manager import manager_bp
    from app.routes.resident import resident_bp
    from app.routes.inventory import inventory_bp
    from app.routes.explorer import explorer_bp
    from app.routes.employees import employees_bp
    from app.routes.allocation import allocation_bp
    from app.routes.maintenance import maintenance_bp
    from app.routes.billing import billing_bp
    from app.routes.analytics import analytics_bp
    from app.routes.agent import agent_bp
    from app.routes.import_routes import import_bp
    from app.routes.expiry import expiry_bp
    from app.routes.notification import notification_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(health_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(manager_bp)
    app.register_blueprint(resident_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(explorer_bp)
    app.register_blueprint(employees_bp)
    app.register_blueprint(allocation_bp)
    app.register_blueprint(maintenance_bp)
    app.register_blueprint(billing_bp)
    app.register_blueprint(analytics_bp)
    app.register_blueprint(agent_bp)
    app.register_blueprint(import_bp)
    app.register_blueprint(expiry_bp)
    app.register_blueprint(notification_bp)


def _exempt_api_from_csrf(app: Flask) -> None:
    """
    Exempt all /api/* endpoints from CSRF.

    Uses Flask-WTF's csrf.exempt() on every view function whose
    URL starts with /api/. This is the officially supported approach.
    HTML form endpoints retain full CSRF protection.
    """
    from app.extensions import csrf

    # We need an app context to iterate url_map
    with app.app_context():
        to_exempt = []
        for rule in app.url_map.iter_rules():
            if rule.rule.startswith("/api/"):
                vf = app.view_functions.get(rule.endpoint)
                if vf and vf not in to_exempt:
                    to_exempt.append(vf)
        for vf in to_exempt:
            try:
                csrf.exempt(vf)
            except Exception:
                pass

    # Inject CSRF token into every template (used by <meta> tag)
    @app.context_processor
    def _inject_csrf():
        try:
            from flask_wtf.csrf import generate_csrf
            return {"csrf_token_value": generate_csrf()}
        except Exception:
            return {"csrf_token_value": ""}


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


def _register_cli_commands(app: Flask) -> None:
    """Register one-time administrative bootstrap CLI commands."""
    import click

    @app.cli.command("create-admin")
    @click.option("--email", prompt=True, help="Admin login email")
    @click.option("--name", prompt="Full name", help="Admin display name")
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    @click.option("--force", is_flag=True, default=False, help="Allow creating another admin if one exists")
    def create_admin_cmd(email: str, name: str, password: str, force: bool):
        """Secure one-time CLI command to bootstrap the initial Admin account."""
        from app.models.user import User
        from app.models.audit import AuditLog
        from app.services.auth_service import create_user

        if not force and User.query.filter_by(role="admin").first() is not None:
            raise click.ClickException(
                "An Admin account already exists. Pass --force to create an additional admin."
            )
        user = create_user(name, email, password, role="admin")
        db.session.add(AuditLog(
            user_id=user.id,
            entity_type="User",
            entity_id=user.id,
            action="create",
            description=f"CLI bootstrap created admin account: {user.email}",
        ))
        db.session.commit()
        click.echo(f"Created admin account #{user.id}: {user.email}")
