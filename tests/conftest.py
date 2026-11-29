"""Officer auth stays on during tests unless a test sets AUTH_DEV_BYPASS."""

import asyncio
import os
from datetime import datetime, timezone

# Lifespan must not download live feeds while the suite imports TestClient.
os.environ.setdefault("VANTA_DISABLE_EAGER_INGEST", "1")

import aiosqlite
import pytest
from pydantic import SecretStr

from backend.auth.passwords import hash_password
from backend.auth.sessions import DB_PATH as SESSION_DB_PATH
from backend.auth.sessions import authenticate, ensure_auth_tables
from backend.config import settings

_HEADER_CACHE: dict[str, dict[str, str]] = {}
TEST_OFFICER_USERNAME = "watch.officer"
TEST_OFFICER_PASSWORD = "correct-horse"


@pytest.fixture(autouse=True)
def _auth_on_unless_test_opts_into_bypass(monkeypatch):
    """A developer .env must not leave the suite unsigned. Opt in with AUTH_DEV_BYPASS."""
    monkeypatch.setattr(settings, "AUTH_DEV_BYPASS", False)


@pytest.fixture
def officer_headers(monkeypatch):
    """Signed-in bootstrap officer for routes that used to run with authentication off."""
    monkeypatch.setattr(settings, "AUTH_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "AUTH_REQUIRED", True)
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_USERNAME", TEST_OFFICER_USERNAME)
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_PASSWORD", SecretStr(TEST_OFFICER_PASSWORD))
    monkeypatch.setattr(settings, "BOOTSTRAP_OFFICER_DISPLAY_NAME", "Watch Officer")

    path = SESSION_DB_PATH
    cached = _HEADER_CACHE.get(path)
    if cached:
        return cached

    async def _provision() -> dict[str, str]:
        now = datetime.now(timezone.utc).isoformat()
        async with aiosqlite.connect(path) as db:
            await ensure_auth_tables(db)
            digest = hash_password(TEST_OFFICER_PASSWORD)
            async with db.execute(
                "SELECT id FROM officers WHERE username = ?",
                (TEST_OFFICER_USERNAME,),
            ) as cur:
                row = await cur.fetchone()
            if row:
                await db.execute(
                    "UPDATE officers SET password_hash = ?, display_name = ? WHERE username = ?",
                    (digest, "Watch Officer", TEST_OFFICER_USERNAME),
                )
            else:
                await db.execute(
                    """
                    INSERT INTO officers (id, username, display_name, password_hash, created_at, last_login_at)
                    VALUES (?, ?, ?, ?, ?, NULL)
                    """,
                    ("officer-test-fixture", TEST_OFFICER_USERNAME, "Watch Officer", digest, now),
                )
            await db.commit()
        result = await authenticate(TEST_OFFICER_USERNAME, TEST_OFFICER_PASSWORD)
        assert result and result.get("token")
        return {"Authorization": f"Bearer {result['token']}"}

    headers = asyncio.run(_provision())
    _HEADER_CACHE[path] = headers
    return headers
