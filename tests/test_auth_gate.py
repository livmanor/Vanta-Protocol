"""Officer routes require a session unless AUTH_DEV_BYPASS is explicitly on."""

import asyncio
import logging

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from backend.auth.settings import auth_required, dev_bypass_enabled, log_auth_posture
from backend.auth.sessions import ensure_bootstrap_officer
from backend.config import Settings, settings
from backend.db import init_db
from backend.main import app


def _isolate_db(monkeypatch, tmp_path, name: str) -> str:
    db_path = str(tmp_path / name)
    monkeypatch.setattr(settings, "DATABASE_PATH", db_path)
    monkeypatch.setattr("backend.db.DB_PATH", db_path)
    monkeypatch.setattr("backend.auth.sessions.DB_PATH", db_path)
    monkeypatch.setattr("backend.auth.citizens.DB_PATH", db_path)
    return db_path


@pytest.fixture
def auth_client(tmp_path, monkeypatch):
    _isolate_db(monkeypatch, tmp_path, "auth-gate.db")
    monkeypatch.setattr(settings, "AUTH_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_USERNAME", "watch.officer")
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_PASSWORD", SecretStr("correct-horse"))
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_DISPLAY_NAME", "Watch Officer")
    asyncio.run(init_db())
    asyncio.run(ensure_bootstrap_officer())
    with TestClient(app) as client:
        yield client


@pytest.fixture
def open_client(tmp_path, monkeypatch):
    _isolate_db(monkeypatch, tmp_path, "no-officer.db")
    monkeypatch.setattr(settings, "AUTH_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_USERNAME", "")
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_PASSWORD", SecretStr(""))
    asyncio.run(init_db())
    with TestClient(app) as client:
        yield client


@pytest.fixture
def bypass_client(tmp_path, monkeypatch):
    _isolate_db(monkeypatch, tmp_path, "bypass.db")
    monkeypatch.setattr(settings, "AUTH_DEV_BYPASS", True)
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_USERNAME", "")
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_PASSWORD", SecretStr(""))
    asyncio.run(init_db())
    with TestClient(app) as client:
        yield client


OFFICER_ROUTES = [
    ("GET", "/api/units"),
    ("GET", "/api/incidents"),
    ("GET", "/api/incidents/triage"),
    ("GET", "/api/agents/status"),
    ("GET", "/api/risk-zones"),
    ("GET", "/api/contacts"),
    ("GET", "/api/weather"),
    ("GET", "/api/alerts"),
    ("GET", "/api/hazards"),
    ("GET", "/api/hazards/modules"),
    ("GET", "/api/replay?date=2024-09-01"),
    ("GET", "/api/auth/me"),
    ("GET", "/api/sources"),
    ("GET", "/api/blocked-roads"),
    ("GET", "/api/citizen-reports"),
    ("POST", "/api/agents/predict/chat"),
    ("POST", "/api/sos/send"),
    ("POST", "/api/operations-calendar/refresh"),
]


@pytest.mark.parametrize("method,path", OFFICER_ROUTES)
def test_officer_routes_reject_anonymous(auth_client, method, path):
    response = auth_client.request(method, path)
    assert response.status_code == 401, response.text


def test_officer_routes_allow_a_session(auth_client):
    login = auth_client.post(
        "/api/auth/login",
        json={"username": "watch.officer", "password": "correct-horse"},
    )
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['token']}"}
    me = auth_client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["username"] == "watch.officer"
    for path in ("/api/units", "/api/incidents", "/api/agents/status"):
        allowed = auth_client.get(path, headers=headers)
        assert allowed.status_code == 200, path


def test_public_routes_stay_open(auth_client):
    health = auth_client.get("/api/health")
    assert health.status_code == 200

    config = auth_client.get("/api/auth/config")
    assert config.status_code == 200
    body = config.json()
    assert body["required"] is True
    assert body["dev_bypass"] is False
    assert body["bootstrap_ready"] is True
    assert body["setup_error"] is None

    registered = auth_client.post(
        "/api/citizen/register",
        json={"username": "field.reporter", "password": "secret12", "display_name": "Asha"},
    )
    assert registered.status_code == 200, registered.text

    # Twilio callback stays reachable without an officer session. Unconfigured returns 503, not 401.
    callback = auth_client.post("/api/sos/status")
    assert callback.status_code != 401


def test_missing_bootstrap_explains_how_to_set_it(open_client):
    config = open_client.get("/api/auth/config")
    assert config.status_code == 200
    body = config.json()
    assert body["bootstrap_ready"] is False
    assert "BOOTSTRAP_OFFICER_USERNAME" in body["setup_error"]
    assert "BOOTSTRAP_OFFICER_PASSWORD" in body["setup_error"]
    assert ".env" in body["setup_error"]

    login = open_client.post("/api/auth/login", json={"username": "officer", "password": "secret"})
    assert login.status_code == 503
    assert "BOOTSTRAP_OFFICER_USERNAME" in login.json()["detail"]
    assert "BOOTSTRAP_OFFICER_PASSWORD" in login.json()["detail"]

    assert open_client.get("/api/units").status_code == 401
    assert open_client.get("/api/health").status_code == 200


def test_dev_bypass_opens_routes_only_when_explicit(bypass_client):
    assert Settings.model_fields["AUTH_DEV_BYPASS"].default is False
    assert Settings.model_fields["AUTH_REQUIRED"].default is True
    assert bypass_client.get("/api/units").status_code == 200
    # The shared local-dev identity is not a signed-in session.
    assert bypass_client.get("/api/auth/me").status_code == 401


def test_auth_required_false_does_not_open_routes(tmp_path, monkeypatch):
    _isolate_db(monkeypatch, tmp_path, "flag-false.db")
    monkeypatch.setattr(settings, "AUTH_REQUIRED", False)
    monkeypatch.setattr(settings, "AUTH_DEV_BYPASS", False)
    assert dev_bypass_enabled() is False
    assert auth_required() is True
    asyncio.run(init_db())
    with TestClient(app) as client:
        assert client.get("/api/units").status_code == 401


def test_bypass_and_missing_bootstrap_are_logged(monkeypatch, caplog):
    monkeypatch.setattr(settings, "AUTH_DEV_BYPASS", True)
    with caplog.at_level(logging.WARNING, logger="vanta.auth"):
        log_auth_posture()
    assert "AUTH_DEV_BYPASS=true" in caplog.text

    caplog.clear()
    monkeypatch.setattr(settings, "AUTH_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "AUTH_REQUIRED", False)
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_USERNAME", "  ")
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_PASSWORD", SecretStr(""))
    with caplog.at_level(logging.INFO, logger="vanta.auth"):
        log_auth_posture()
    assert "AUTH_REQUIRED=false is ignored" in caplog.text
    assert "BOOTSTRAP_OFFICER_USERNAME" in caplog.text
    assert "BOOTSTRAP_OFFICER_PASSWORD" in caplog.text
