import aiosqlite
import json
from datetime import datetime, timezone
from backend.config import settings
from backend.models import Incident, Unit, BlockedRoad

DB_PATH = settings.DATABASE_PATH

async def get_db():
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    return db

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        # Incidents table (starts empty, filled only via real officer input)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS incidents (
                id TEXT PRIMARY KEY,
                lat REAL NOT NULL,
                lng REAL NOT NULL,
                type TEXT NOT NULL,
                urgency INTEGER NOT NULL,
                people INTEGER NOT NULL,
                vulnerable INTEGER NOT NULL,
                message TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                status TEXT NOT NULL,
                source TEXT NOT NULL
            );
        """)
        
        # Units table (starts empty, registered only via real officer input)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS units (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                lat REAL NOT NULL,
                lng REAL NOT NULL,
                capacity INTEGER NOT NULL,
                status TEXT NOT NULL,
                station TEXT NOT NULL,
                position_updated_at TEXT NOT NULL
            );
        """)

        # Blocked roads table
        await db.execute("""
            CREATE TABLE IF NOT EXISTS blocked_roads (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                geometry TEXT NOT NULL,
                reason TEXT NOT NULL,
                reported_by TEXT NOT NULL,
                timestamp TEXT NOT NULL
            );
        """)

        # Officer decisions audit log (human-in-the-loop tracking)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS officer_decisions (
                id TEXT PRIMARY KEY,
                decision_type TEXT NOT NULL,
                details TEXT NOT NULL,
                officer_id TEXT NOT NULL,
                approved_at TEXT NOT NULL
            );
        """)
        await db.execute("""CREATE TABLE IF NOT EXISTS contacts (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, phone TEXT NOT NULL UNIQUE,
            area TEXT NOT NULL, group_name TEXT NOT NULL, created_at TEXT NOT NULL
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS operations_calendar (
            id TEXT PRIMARY KEY, event_json TEXT NOT NULL, valid_from TEXT NOT NULL,
            valid_until TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS sos_send_logs (
            id TEXT PRIMARY KEY, sent_at TEXT NOT NULL, officer_id TEXT NOT NULL,
            message TEXT NOT NULL, recipients_json TEXT NOT NULL, status TEXT NOT NULL,
            test_mode INTEGER NOT NULL
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS grid_cells (
            id TEXT PRIMARY KEY,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            elevation_m REAL,
            fetched_at TEXT
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS htp_snapshot (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            fetched_at TEXT NOT NULL,
            point_count INTEGER NOT NULL,
            zone_filter TEXT,
            points_json TEXT NOT NULL
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS feed_snapshot (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            fetched_at TEXT NOT NULL,
            hotspot_count INTEGER NOT NULL,
            phase TEXT NOT NULL,
            zones_json TEXT NOT NULL
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS ibtracs_snapshot (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            fetched_at TEXT,
            payload_json TEXT NOT NULL
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS rain_forecast_log (
            for_date TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            ml_rain_mm REAL NOT NULL,
            ml_p_heavy REAL NOT NULL,
            open_meteo_rain_mm REAL NOT NULL,
            open_meteo_precip_prob_pct REAL NOT NULL,
            actual_rain_mm REAL,
            actual_filled_at TEXT
        )""")
        from backend.auth.sessions import ensure_auth_tables
        from backend.auth.citizens import ensure_citizen_tables, ensure_upload_dir
        from backend.data_sources.cap_alerts import ensure_cap_table
        from backend.agents.predict_chat import ensure_predict_chat_tables
        await ensure_auth_tables(db)
        await ensure_citizen_tables(db)
        await ensure_cap_table(db)
        await ensure_predict_chat_tables(db)
        await db.commit()
        ensure_upload_dir()


async def save_htp_snapshot(points: list, fetched_at: str, zone_filter: str | None = None) -> None:
    """Persist the last successful HTP catalog. Replaces the single row."""
    payload = json.dumps(points, ensure_ascii=False)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO htp_snapshot (id, fetched_at, point_count, zone_filter, points_json)
            VALUES (1, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                fetched_at = excluded.fetched_at,
                point_count = excluded.point_count,
                zone_filter = excluded.zone_filter,
                points_json = excluded.points_json
            """,
            (fetched_at, len(points), zone_filter, payload),
        )
        await db.commit()


async def load_htp_snapshot() -> dict | None:
    """Return the latest HTP snapshot or None when none has been saved."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT fetched_at, point_count, zone_filter, points_json FROM htp_snapshot WHERE id = 1"
        ) as cursor:
            row = await cursor.fetchone()
    if not row:
        return None
    try:
        points = json.loads(row["points_json"] or "[]")
    except json.JSONDecodeError:
        return None
    if not isinstance(points, list) or not points:
        return None
    return {
        "fetched_at": row["fetched_at"],
        "point_count": row["point_count"],
        "zone_filter": row["zone_filter"],
        "points": points,
    }


async def save_feed_snapshot(zones: list, fetched_at: str, phase: str) -> None:
    """Replace the single scored-hotspot snapshot. Empty input is not stored."""
    if not zones:
        return
    payload = json.dumps(zones, ensure_ascii=False)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO feed_snapshot (id, fetched_at, hotspot_count, phase, zones_json)
            VALUES (1, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                fetched_at = excluded.fetched_at,
                hotspot_count = excluded.hotspot_count,
                phase = excluded.phase,
                zones_json = excluded.zones_json
            """,
            (fetched_at, len(zones), phase, payload),
        )
        await db.commit()


async def load_feed_snapshot() -> dict | None:
    """Latest scored hotspot snapshot, or None when this database has never stored one."""
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT fetched_at, hotspot_count, phase, zones_json FROM feed_snapshot WHERE id = 1"
            ) as cursor:
                row = await cursor.fetchone()
    except Exception:
        return None
    if not row:
        return None
    try:
        zones = json.loads(row["zones_json"] or "[]")
    except json.JSONDecodeError:
        return None
    if not isinstance(zones, list) or not zones:
        return None
    return {
        "fetched_at": row["fetched_at"],
        "hotspot_count": row["hotspot_count"],
        "phase": row["phase"],
        "zones": zones,
    }


async def save_ibtracs_snapshot(payload: dict) -> None:
    """Persist the last successful IBTrACS ACTIVE parse."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO ibtracs_snapshot (id, fetched_at, payload_json)
            VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                fetched_at = excluded.fetched_at,
                payload_json = excluded.payload_json
            """,
            (payload.get("fetched_at"), json.dumps(payload, ensure_ascii=False)),
        )
        await db.commit()


async def load_ibtracs_snapshot() -> dict | None:
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT payload_json FROM ibtracs_snapshot WHERE id = 1"
            ) as cursor:
                row = await cursor.fetchone()
    except Exception:
        return None
    if not row:
        return None
    try:
        payload = json.loads(row["payload_json"] or "{}")
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) and payload else None


# --- Incidents CRUD ---
async def fetch_incidents():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM incidents ORDER BY timestamp DESC") as cursor:
            rows = await cursor.fetchall()
            return [
                Incident(
                    id=row["id"],
                    lat=row["lat"],
                    lng=row["lng"],
                    type=row["type"],
                    urgency=row["urgency"],
                    people=row["people"],
                    vulnerable=bool(row["vulnerable"]),
                    message=row["message"],
                    timestamp=row["timestamp"],
                    status=row["status"],
                    source=row["source"]
                )
                for row in rows
            ]

async def insert_incident(incident: Incident):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO incidents (id, lat, lng, type, urgency, people, vulnerable, message, timestamp, status, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                incident.id, incident.lat, incident.lng, incident.type, incident.urgency,
                incident.people, 1 if incident.vulnerable else 0, incident.message,
                incident.timestamp, incident.status, incident.source
            )
        )
        await db.commit()

async def update_incident_status(incident_id: str, status: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "UPDATE incidents SET status = ? WHERE id = ?",
            (status, incident_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def delete_incident(incident_id: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("DELETE FROM incidents WHERE id = ?", (incident_id,))
        await db.commit()
        return cursor.rowcount > 0

# --- Units CRUD ---
async def fetch_units():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM units ORDER BY position_updated_at DESC") as cursor:
            rows = await cursor.fetchall()
            return [
                Unit(
                    id=row["id"],
                    kind=row["kind"],
                    lat=row["lat"],
                    lng=row["lng"],
                    capacity=row["capacity"],
                    status=row["status"],
                    station=row["station"],
                    position_updated_at=row["position_updated_at"]
                )
                for row in rows
            ]

async def insert_unit(unit: Unit):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO units (id, kind, lat, lng, capacity, status, station, position_updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                unit.id, unit.kind, unit.lat, unit.lng, unit.capacity, unit.status, unit.station, unit.position_updated_at
            )
        )
        await db.commit()

async def update_unit_status(unit_id: str, status: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        now_iso = datetime.now(timezone.utc).isoformat()
        cursor = await db.execute(
            "UPDATE units SET status = ?, position_updated_at = ? WHERE id = ?",
            (status, now_iso, unit_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def delete_unit(unit_id: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("DELETE FROM units WHERE id = ?", (unit_id,))
        await db.commit()
        return cursor.rowcount > 0

# --- Blocked Roads CRUD ---
async def fetch_blocked_roads():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM blocked_roads ORDER BY timestamp DESC") as cursor:
            rows = await cursor.fetchall()
            return [
                BlockedRoad(
                    id=row["id"],
                    name=row["name"],
                    geometry=json.loads(row["geometry"]),
                    reason=row["reason"],
                    reported_by=row["reported_by"],
                    timestamp=row["timestamp"]
                )
                for row in rows
            ]

async def insert_blocked_road(blocked_road: BlockedRoad):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO blocked_roads (id, name, geometry, reason, reported_by, timestamp)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                blocked_road.id, blocked_road.name, json.dumps(blocked_road.geometry),
                blocked_road.reason, blocked_road.reported_by, blocked_road.timestamp
            )
        )
        await db.commit()

# --- Officer Decisions (Human-in-the-loop Log) ---
async def log_officer_decision(decision_id: str, decision_type: str, details: dict, officer_id: str = "Officer-ControlRoom"):
    async with aiosqlite.connect(DB_PATH) as db:
        now_iso = datetime.now(timezone.utc).isoformat()
        await db.execute(
            """
            INSERT INTO officer_decisions (id, decision_type, details, officer_id, approved_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (decision_id, decision_type, json.dumps(details), officer_id, now_iso)
        )
        await db.commit()


async def fetch_grid_elevations() -> dict:
    """Return cached grid elevations keyed by cell id. Missing elevation stays null."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT id, lat, lon, elevation_m, fetched_at FROM grid_cells") as cursor:
            rows = await cursor.fetchall()
    return {row["id"]: {"lat": row["lat"], "lon": row["lon"], "elevation_m": row["elevation_m"], "fetched_at": row["fetched_at"]} for row in rows}


async def save_grid_elevations(rows: list) -> None:
    """Store elevation once. A later call does not overwrite a value already saved."""
    if not rows:
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executemany(
            """
            INSERT INTO grid_cells (id, lat, lon, elevation_m, fetched_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                lat = excluded.lat,
                lon = excluded.lon,
                elevation_m = COALESCE(grid_cells.elevation_m, excluded.elevation_m),
                fetched_at = CASE
                    WHEN grid_cells.elevation_m IS NULL THEN excluded.fetched_at
                    ELSE grid_cells.fetched_at
                END
            """,
            rows,
        )
        await db.commit()


async def upsert_rain_forecast_log(
    for_date: str,
    ml_rain_mm: float,
    ml_p_heavy: float,
    open_meteo_rain_mm: float,
    open_meteo_precip_prob_pct: float,
) -> None:
    """Insert or update a single day's forecast log entry (one row per for_date)."""
    now_iso = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO rain_forecast_log (
                for_date, created_at, ml_rain_mm, ml_p_heavy,
                open_meteo_rain_mm, open_meteo_precip_prob_pct
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(for_date) DO UPDATE SET
                created_at = excluded.created_at,
                ml_rain_mm = excluded.ml_rain_mm,
                ml_p_heavy = excluded.ml_p_heavy,
                open_meteo_rain_mm = excluded.open_meteo_rain_mm,
                open_meteo_precip_prob_pct = excluded.open_meteo_precip_prob_pct
            """,
            (for_date, now_iso, ml_rain_mm, ml_p_heavy, open_meteo_rain_mm, open_meteo_precip_prob_pct),
        )
        await db.commit()


async def get_rain_forecast_scorecard() -> dict:
    """Return logged forecast counts, MAE comparison, and winner (only if >= 30 days)."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT for_date, ml_rain_mm, open_meteo_rain_mm, actual_rain_mm "
            "FROM rain_forecast_log ORDER BY for_date ASC"
        ) as cursor:
            rows = await cursor.fetchall()

    days_logged = len(rows)
    filled = [r for r in rows if r["actual_rain_mm"] is not None]
    days_with_actuals = len(filled)

    mae_comparison = None
    if days_with_actuals > 0:
        ml_err = [abs(float(r["ml_rain_mm"]) - float(r["actual_rain_mm"])) for r in filled]
        om_err = [abs(float(r["open_meteo_rain_mm"]) - float(r["actual_rain_mm"])) for r in filled]
        pers_err = [
            abs(float(filled[idx - 1]["actual_rain_mm"]) - float(filled[idx]["actual_rain_mm"]))
            for idx in range(1, len(filled))
        ]
        mae_comparison = {
            "ml_mae_mm": round(sum(ml_err) / len(ml_err), 4),
            "open_meteo_mae_mm": round(sum(om_err) / len(om_err), 4),
            "persistence_mae_mm": round(sum(pers_err) / len(pers_err), 4) if pers_err else None,
        }

    sufficient = days_logged >= 30 and days_with_actuals >= 30
    winner = None
    if sufficient and mae_comparison is not None:
        ml_m = mae_comparison["ml_mae_mm"]
        om_m = mae_comparison["open_meteo_mae_mm"]
        winner = "ml" if ml_m < om_m else ("open_meteo" if om_m < ml_m else "tie")

    return {
        "days_logged": days_logged,
        "days_with_actuals": days_with_actuals,
        "mae_comparison": mae_comparison,
        "winner": winner,
        "note": None if sufficient else "insufficient data",
    }

