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
            -- 0.7.0. New tables only (no new columns in old tables), so 0.5/0.6 still run on
            -- this database after a rollback.
            CREATE TABLE IF NOT EXISTS recipes (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, settings TEXT NOT NULL,
                created_at TEXT, updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS processed_extra (
                raw_id TEXT PRIMARY KEY, recipe TEXT, set_id TEXT
            );
            CREATE TABLE IF NOT EXISTS sets (
                id TEXT PRIMARY KEY, label TEXT, created_at TEXT, reprocess INTEGER, status TEXT
            );
            CREATE TABLE IF NOT EXISTS set_items (
                set_id TEXT, asset_id TEXT, name TEXT, settings TEXT, status TEXT, error TEXT,
                output_id TEXT, pos INTEGER, PRIMARY KEY (set_id, asset_id)
            );
            """
        )


SCHEMA = 3  # 1 = up to 0.5.x, 2 = 0.6.0 (per-LUT settings "lut_meta"), 3 = 0.7.0 (recipes, sets)


def backup(tag):
    """Consistent copy of state.db (works while the file is in use). Kept if it exists."""
    path = f"{config.DB_PATH}.{tag}"
    if not os.path.exists(path):
        with _lock:
            src = sqlite3.connect(config.DB_PATH)
            dst = sqlite3.connect(path)
            with dst:
                src.backup(dst)
            src.close()
            dst.close()
    return path


def migrate(favourite_recipe=None):
    """Upgrade stored data in place, one schema step at a time (0.5.x data goes 1 -> 2 -> 3).
    Before the first change state.db is copied to state.db.before-schema-N, so an update
    can always be rolled back. favourite_recipe(lut, params) -> settings builds the
    favourite recipe from the old favourite (step 3)."""
    current = get_setting("schema_version", 1)
    if current >= SCHEMA:
        return None
    path = backup(f"before-schema-{SCHEMA}")
    if current < 2:
        if get_setting("lut_meta") is None:
            set_setting("lut_meta", {})  # existing LUTs: normal input, 100 % strength = unchanged
        set_setting("schema_version", 2)
    if current < 3:
        if favourite_recipe and get_setting("favorite_recipe") is None and get_setting("favorite_lut"):
            lut = get_setting("favorite_lut")
            settings = favourite_recipe(lut, get_setting("favorite_params") or {})
            name = "Favourite" + (f" ({lut.split(':', 1)[1].rsplit('.', 1)[0]})" if lut else "")
            rid = add_recipe(name, settings)
            set_setting("favorite_recipe", rid)
        set_setting("schema_version", 3)
    return path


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


def set_processed_extra(raw_id, recipe=None, set_id=None):
    with _lock, _conn() as c:
        c.execute("INSERT OR REPLACE INTO processed_extra VALUES (?,?,?)", (raw_id, recipe, set_id))


def get_processed(raw_id):
    with _lock, _conn() as c:
        row = c.execute("SELECT p.*, e.recipe, e.set_id FROM processed p LEFT JOIN processed_extra e "
                        "ON e.raw_id = p.raw_id WHERE p.raw_id=?", (raw_id,)).fetchone()
    return dict(row) if row else None


def delete_processed(raw_id):
    with _lock, _conn() as c:
        c.execute("DELETE FROM processed WHERE raw_id=?", (raw_id,))
        c.execute("DELETE FROM processed_extra WHERE raw_id=?", (raw_id,))


def history(limit=200):
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT p.*, e.recipe, e.set_id FROM processed p LEFT JOIN processed_extra e "
            "ON e.raw_id = p.raw_id ORDER BY p.created_at DESC LIMIT ?", (limit,)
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


# ---- recipes ----
def _recipe(row):
    d = dict(row)
    d["settings"] = json.loads(d["settings"])
    return d


def list_recipes():
    with _lock, _conn() as c:
        rows = c.execute("SELECT * FROM recipes ORDER BY name COLLATE NOCASE").fetchall()
    return [_recipe(r) for r in rows]


def get_recipe(rid):
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM recipes WHERE id=?", (rid,)).fetchone()
    return _recipe(row) if row else None


def add_recipe(name, settings):
    import uuid
    rid = uuid.uuid4().hex[:10]
    with _lock, _conn() as c:
        c.execute("INSERT INTO recipes VALUES (?,?,?,?,?)", (rid, name, json.dumps(settings), now(), now()))
    return rid


def update_recipe(rid, name=None, settings=None):
    with _lock, _conn() as c:
        if name is not None:
            c.execute("UPDATE recipes SET name=?, updated_at=? WHERE id=?", (name, now(), rid))
        if settings is not None:
            c.execute("UPDATE recipes SET settings=?, updated_at=? WHERE id=?", (json.dumps(settings), now(), rid))


def delete_recipe(rid):
    with _lock, _conn() as c:
        c.execute("DELETE FROM recipes WHERE id=?", (rid,))


# ---- sets (Apply to set) ----
def add_set(set_id, label, reprocess, items):
    with _lock, _conn() as c:
        c.execute("INSERT INTO sets VALUES (?,?,?,?,?)", (set_id, label, now(), int(bool(reprocess)), "queued"))
        c.executemany("INSERT INTO set_items VALUES (?,?,?,?,?,?,?,?)",
                      [(set_id, it["asset_id"], it.get("name"), json.dumps(it["settings"]), "queued", None, None, i)
                       for i, it in enumerate(items)])


def set_status(set_id, status):
    with _lock, _conn() as c:
        c.execute("UPDATE sets SET status=? WHERE id=?", (status, set_id))


def update_set_item(set_id, asset_id, status, error=None, output_id=None):
    with _lock, _conn() as c:
        c.execute("UPDATE set_items SET status=?, error=?, output_id=COALESCE(?, output_id) "
                  "WHERE set_id=? AND asset_id=?", (status, error, output_id, set_id, asset_id))


def get_set(set_id):
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM sets WHERE id=?", (set_id,)).fetchone()
        if not row:
            return None
        items = c.execute("SELECT * FROM set_items WHERE set_id=? ORDER BY pos", (set_id,)).fetchall()
    d = dict(row)
    d["reprocess"] = bool(d["reprocess"])
    d["items"] = [dict(i, settings=json.loads(i["settings"])) for i in items]
    return d


def list_sets(limit=20):
    with _lock, _conn() as c:
        rows = c.execute("SELECT id FROM sets ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [get_set(r["id"]) for r in rows]
