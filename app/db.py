"""Small SQLite store: processed pictures, settings and the activity log."""
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone

from . import config

_lock = threading.Lock()


def _conn():
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init():
    with _lock, _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS processed (
                raw_id TEXT PRIMARY KEY,
                output_id TEXT NOT NULL,
                album_id TEXT,
                album_name TEXT,
                lut TEXT,
                mode TEXT,
                params TEXT,
                filename TEXT,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT, level TEXT, message TEXT
            );
            """
        )


SCHEMA = 2  # 1 = up to 0.5.x, 2 = 0.6.0 (per-LUT settings "lut_meta")


def migrate():
    """Upgrade stored data in place. Before the first change, state.db is copied to
    state.db.before-schema-N so an update can always be rolled back."""
    current = get_setting("schema_version", 1)
    if current >= SCHEMA:
        return None
    backup = f"{config.DB_PATH}.before-schema-{SCHEMA}"
    if not os.path.exists(backup):
        with _lock:
            src = sqlite3.connect(config.DB_PATH)
            dst = sqlite3.connect(backup)
            with dst:
                src.backup(dst)  # consistent copy, even while the file is in use
            src.close()
            dst.close()
    if get_setting("lut_meta") is None:
        set_setting("lut_meta", {})  # existing LUTs: normal input, 100 % strength = unchanged
    set_setting("schema_version", SCHEMA)
    return backup


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---- settings ----
def get_setting(key, default=None):
    with _lock, _conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(key, value):
    with _lock, _conn() as c:
        c.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )


# ---- processed ----
def is_processed(raw_id):
    with _lock, _conn() as c:
        return c.execute("SELECT 1 FROM processed WHERE raw_id=?", (raw_id,)).fetchone() is not None


def processed_ids():
    with _lock, _conn() as c:
        return {r["raw_id"] for r in c.execute("SELECT raw_id FROM processed")}


def add_processed(raw_id, output_id, album_id, album_name, lut, mode, params, filename):
    with _lock, _conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO processed VALUES (?,?,?,?,?,?,?,?,?)",
            (raw_id, output_id, album_id, album_name, lut, mode,
             json.dumps(params), filename, now()),
        )


def get_processed(raw_id):
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM processed WHERE raw_id=?", (raw_id,)).fetchone()
    return dict(row) if row else None


def delete_processed(raw_id):
    with _lock, _conn() as c:
        c.execute("DELETE FROM processed WHERE raw_id=?", (raw_id,))


def history(limit=200):
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT * FROM processed ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["params"] = json.loads(d["params"] or "{}")
        out.append(d)
    return out


# ---- log ----
def log(message, level="info"):
    print(f"[{level}] {message}", flush=True)
    with _lock, _conn() as c:
        c.execute("INSERT INTO log(ts, level, message) VALUES(?,?,?)", (now(), level, message))
        c.execute("DELETE FROM log WHERE id NOT IN (SELECT id FROM log ORDER BY id DESC LIMIT 1000)")


def recent_log(limit=200):
    with _lock, _conn() as c:
        rows = c.execute("SELECT * FROM log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]
