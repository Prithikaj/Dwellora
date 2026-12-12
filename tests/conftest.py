"""
dwellora — Pytest configuration and shared fixtures.

ISOLATION DESIGN
----------------
Flask-Login stores identity in the client's HTTP session cookie.
Each test client has its own cookie jar and is fully independent.

A persistent server-side app context interferes with Flask-Login's
per-request `g` object. So:

  - `app`         session-scoped — Flask app instance, NO pushed context
  - `ctx`         function-scoped — fresh app context per test, auto-popped
  - `client`      function-scoped — unauthenticated HTTP client
  - `*_client`    function-scoped — pre-authenticated HTTP clients

Tests that call service functions directly use the `ctx` fixture.
Tests that use HTTP routes use *_client fixtures.
Never mix ctx + *_client in the same test.
"""

import pytest
from app import create_app
from app.extensions import db as _db


@pytest.fixture(scope="session")
def app():
    """Session-scoped Flask app — no context pushed here."""
    return create_app("testing")


@pytest.fixture(scope="function")
def ctx(app):
    """
    Function-scoped app context for direct service/model tests.
    Automatically cleaned up after each test.
    """
    context = app.app_context()
    context.push()
    yield app
    _db.session.remove()
    context.pop()


@pytest.fixture(scope="function")
def client(app):
    """Unauthenticated test client — fresh cookie jar per test."""
    return app.test_client()


@pytest.fixture(scope="session")
def runner(app):
    return app.test_cli_runner()


# --------------------------------------------------------------------------- #
# Pre-authenticated clients (function-scoped, fully isolated)                 #
# --------------------------------------------------------------------------- #

def _make_client(app, email, password):
    c = app.test_client()
    c.post("/auth/login",
           data={"email": email, "password": password},
           follow_redirects=False)
    return c


@pytest.fixture(scope="function")
def admin_client(app):
    return _make_client(app, "admin@dwellora.local", "Admin@1234!")


@pytest.fixture(scope="function")
def manager_client(app):
    return _make_client(app, "manager@dwellora.local", "Manager@1234!")


@pytest.fixture(scope="function")
def resident_client(app):
    return _make_client(app, "carlos.reyes@dwellora.local", "Resident@1234!")
