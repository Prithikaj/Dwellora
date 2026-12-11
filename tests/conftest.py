"""
dwellora — Pytest configuration and shared fixtures.

The test database (dwellora_test) is migrated and seeded separately
via the commands:

    $env:DATABASE_URL = "postgresql://dwellora:dwellora_pass@localhost:5432/dwellora_test"
    flask db upgrade
    python seed/seed_data.py

conftest.py does NOT wipe and recreate the schema on every run so that:
  1. The seed data is available to all tests.
  2. Test runs remain fast.

Structural/constraint tests that need a clean slate manage their own
rollbacks via db.session.rollback().
"""

import pytest
from app import create_app
from app.extensions import db as _db


@pytest.fixture(scope="session")
def app():
    """Create an application instance configured for testing."""
    application = create_app("testing")
    with application.app_context():
        # Tables already exist from migration + seed — do not drop/recreate.
        yield application
        _db.session.remove()


@pytest.fixture(scope="session")
def client(app):
    """Return a test client for the application."""
    return app.test_client()


@pytest.fixture(scope="session")
def runner(app):
    """Return a CLI test runner."""
    return app.test_cli_runner()
