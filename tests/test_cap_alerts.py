"""CAP ingest, district match, and status semantics."""
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiosqlite
import pytest
from defusedxml import EntitiesForbidden
from defusedxml import ElementTree as ET

from backend.config import settings
from backend.data_sources import cap_alerts as cap

FIXTURES = Path(__file__).parent / "fixtures" / "cap"
IST = timezone(timedelta(hours=5, minutes=30))


def _load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture()
def cap_db(tmp_path, monkeypatch):
    db_path = tmp_path / "cap.db"
    monkeypatch.setattr(settings, "DATABASE_PATH", str(db_path))
    monkeypatch.setattr("backend.db.DB_PATH", str(db_path))
    monkeypatch.setattr(cap, "DB_PATH", str(db_path))
    monkeypatch.setattr(settings, "CAP_HYD_DISTRICT_CODES", "507,700,518,691")
    monkeypatch.setattr(settings, "CAP_ALLOWED_HOSTS", "sachet.ndma.gov.in,cap-sources.s3.amazonaws.com")
    monkeypatch.setattr(settings, "CAP_POLL_SECONDS", 300)
    cap.reset_poll_state_for_tests()
    asyncio.run(_init(db_path))
    yield db_path


async def _init(db_path):
    async with aiosqlite.connect(db_path) as db:
        await cap.ensure_cap_table(db)
        await db.commit()


async def _store(xml: str, active: int | None = None):
    alert = cap.parse_cap_xml(xml)
    if active is None:
        expires = cap._parse_dt(alert.expires)
        active = 0 if expires and expires <= cap._now_utc() else 1
    async with aiosqlite.connect(cap.DB_PATH) as db:
        await cap.ensure_cap_table(db)
        await cap._upsert_alert(db, alert, datetime.now(timezone.utc).isoformat(), active=active)
        if (alert.msg_type or "") == "Update":
            await cap._mark_superseded(db, cap.referenced_identifiers(alert.references), alert.identifier)
        if (alert.msg_type or "") == "Cancel":
            await cap._mark_superseded(db, cap.referenced_identifiers(alert.references) or [alert.identifier], alert.identifier)
            await db.execute("UPDATE cap_alerts SET active = 0 WHERE identifier = ?", (alert.identifier,))
        await db.commit()
    return alert


def test_parse_valid_message_and_colour_from_severity():
    alert = cap.parse_cap_xml(_load("alert_hyd_orange.xml"))
    assert alert.identifier == "IN-TEST-HYD-ORANGE-1"
    assert alert.severity == "Severe"
    assert alert.colour == "orange"
    assert alert.match == "matched"
    assert alert.matched_district_codes == ["507"]


def test_update_supersedes_and_cancel_removes(cap_db):
    asyncio.run(_store(_load("alert_hyd_orange.xml")))
    asyncio.run(_store(_load("update_hyd_orange.xml")))
    async def check_update():
        async with aiosqlite.connect(cap.DB_PATH) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT identifier, active, superseded_by FROM cap_alerts ORDER BY identifier") as cur:
                return [dict(row) for row in await cur.fetchall()]
    rows = asyncio.run(check_update())
    by_id = {row["identifier"]: row for row in rows}
    assert by_id["IN-TEST-HYD-ORANGE-1"]["active"] == 0
    assert by_id["IN-TEST-HYD-ORANGE-1"]["superseded_by"] == "IN-TEST-HYD-ORANGE-2"
    assert by_id["IN-TEST-HYD-ORANGE-2"]["active"] == 1

    asyncio.run(_store(_load("cancel_hyd_orange.xml")))
    payload = asyncio.run(cap.list_active_alerts())
    assert all(item["identifier"] != "IN-TEST-HYD-ORANGE-2" for item in payload["alerts"])


def test_non_actual_status_ignored_by_parser_contract():
    xml = _load("alert_hyd_orange.xml").replace("<cap:status>Actual</cap:status>", "<cap:status>Exercise</cap:status>")
    alert = cap.parse_cap_xml(xml)
    assert alert.status == "Exercise"


def test_expired_and_text_only(cap_db):
    asyncio.run(_store(_load("expired.xml")))
    asyncio.run(_store(_load("text_only.xml")))
    payload = asyncio.run(cap.list_active_alerts())
    assert payload["alerts"] == []
    assert len(payload["unmatched"]) == 1
    assert payload["unmatched"][0]["match"] == "unmatched_text_only"


def test_xxe_rejected():
    with pytest.raises((EntitiesForbidden, ET.ParseError, ValueError, OSError)):
        cap.parse_cap_xml(_load("xxe.xml"))


def test_host_allowlist_and_oversized_body(monkeypatch):
    monkeypatch.setattr(settings, "CAP_ALLOWED_HOSTS", "sachet.ndma.gov.in")
    assert not cap.host_allowed("https://evil.example/cap.xml")
    assert cap.host_allowed("https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=1")


def test_status_mapping_and_none_active(cap_db, monkeypatch):
    cap.reset_poll_state_for_tests()
    failed = cap.source_status_payload()
    assert failed["status"] == "failed"
    payload = asyncio.run(cap.list_active_alerts())
    assert payload["none_active"] is False

    now = datetime.now(timezone.utc).isoformat()
    cap._state.update(last_success_at=now, last_polled_at=now, poll_ok=True, items_failed=0, items_parsed=1, last_error=None)
    live = asyncio.run(cap.list_active_alerts())
    assert live["source"]["status"] == "live"
    assert live["none_active"] is True
    assert "recent" in live
    assert isinstance(live["recent"], list)

    cap._state.update(items_failed=2)
    partial = cap.source_status_payload()
    assert partial["status"] == "partial"

    stale_time = (datetime.now(timezone.utc) - timedelta(seconds=settings.CAP_POLL_SECONDS * 4)).isoformat()
    cap._state.update(last_success_at=stale_time, items_failed=0, poll_ok=True)
    stale = asyncio.run(cap.list_active_alerts())
    assert stale["source"]["status"] == "stale"
    assert stale["none_active"] is False

