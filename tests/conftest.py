"""
dwellora — Pytest configuration and shared fixtures.
"""

import pytest
from app import create_app
from app.extensions import db as _db


@pytest.fixture(scope="session")
def app():
    """Create an application instance configured for testing."""
    application = create_app("testing")
    with application.app_context():
        _db.create_all()
        yield application
        _db.session.remove()
        _db.drop_all()


@pytest.fixture(scope="session")
def client(app):
    """Return a test client for the application."""
    return app.test_client()


@pytest.fixture(scope="session")
def runner(app):
    """Return a CLI test runner."""
    return app.test_cli_runner()
