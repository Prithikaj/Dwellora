"""
dwellora — Phase 1 health-check tests.

Tests:
  1. Flask starts and returns HTTP 200 on /
  2. GET /health returns JSON with expected shape
  3. Database is reachable from the test context
"""

import json
import pytest
from sqlalchemy import text
from app.extensions import db


class TestFlaskStartup:
    """Verify the application factory produces a working app."""

    def test_app_created(self, app):
        """Application instance is not None."""
        assert app is not None

    def test_app_testing_mode(self, app):
        """TESTING flag is True in the testing configuration."""
        assert app.config["TESTING"] is True

    def test_index_returns_200(self, client):
        """GET / returns HTTP 200 and serves the landing page."""
        response = client.get("/")
        assert response.status_code == 200

    def test_index_contains_brand(self, client):
        """Landing page HTML contains the dwellora brand name."""
        response = client.get("/")
        html = response.data.decode("utf-8")
        assert "dwellora" in html.lower()


class TestHealthEndpoint:
    """Verify GET /health returns a well-formed JSON response."""

    def test_health_status_200(self, client):
        """Health endpoint returns HTTP 200 when database is reachable."""
        response = client.get("/health")
        assert response.status_code == 200

    def test_health_content_type_json(self, client):
        """Health endpoint responds with application/json."""
        response = client.get("/health")
        assert response.content_type.startswith("application/json")

    def test_health_payload_shape(self, client):
        """Response JSON contains required keys: status, app, version, database."""
        response = client.get("/health")
        payload = json.loads(response.data)
        assert "status"   in payload
        assert "app"      in payload
        assert "version"  in payload
        assert "database" in payload

    def test_health_app_name(self, client):
        """app field equals 'dwellora'."""
        response = client.get("/health")
        payload = json.loads(response.data)
        assert payload["app"] == "dwellora"

    def test_health_status_ok(self, client):
        """status field equals 'ok' when database is reachable."""
        response = client.get("/health")
        payload = json.loads(response.data)
        assert payload["status"] == "ok"

    def test_health_database_connected(self, client):
        """database field equals 'connected' when PostgreSQL is available."""
        response = client.get("/health")
        payload = json.loads(response.data)
        assert payload["database"] == "connected"


class TestDatabaseConnectivity:
    """Direct SQLAlchemy connectivity checks."""

    def test_database_session_executes(self, app):
        """SQLAlchemy session can execute a trivial query."""
        with app.app_context():
            result = db.session.execute(text("SELECT 1")).scalar()
            assert result == 1

    def test_database_uri_is_set(self, app):
        """SQLALCHEMY_DATABASE_URI is not empty."""
        uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
        assert uri.startswith("postgresql://")
