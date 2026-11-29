"""Keep the suite free of the production AUTH_REQUIRED flag in .env."""

import os

# Lifespan must not download live feeds while the suite imports TestClient.
os.environ.setdefault("VANTA_DISABLE_EAGER_INGEST", "1")

import pytest

from backend.config import settings


@pytest.fixture(autouse=True)
def _auth_off_unless_test_enables_it(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_REQUIRED", False)
