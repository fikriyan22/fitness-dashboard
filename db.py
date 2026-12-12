#!/usr/bin/env python3
"""
SQLite persistence layer for the Fitness Dashboard.

Standard library only (sqlite3). Replaces the previous JSON-file storage
(users.json, sessions.json, invites.json, templates.json, state_<user>.json)
with a single database file: data/fitness.db

Thread safety model
-------------------
The HTTP server is a ThreadingHTTPServer, so request handlers run in
parallel threads. This module therefore:

  * keeps ONE sqlite3 connection per thread (thread-local), opened with
    check_same_thread=False so the object is not bound to a single thread;
  * serializes every write transaction behind a module-level RLock so two
    threads can never interleave a read-modify-write cycle;
  * enables WAL journaling plus a busy_timeout so concurrent readers never
    block the writer.

Public API
----------
    init_db(db_path=None)                      -> create schema
    migrate_from_json(state_dir, db_path=None) -> one-shot JSON -> SQLite import
    current_week_key(now_ts=None)              -> 'YYYY-MM-DD' week key
    count_completed_days(state_dict)           -> int
    check_and_apply_weekly_rollover(user, st)  -> (state_dict, rolled_over)

    get_users() / get_user() / write_users() / delete_user()
    get_sessions() / save_sessions() / delete_sessions_for_user()
    get_invites() / write_invites()
    get_templates() / write_templates()
    get_state() / save_state() / delete_state() / list_state_usernames()
    record_weekly_history() / get_weekly_history()
"""

import datetime
import json
import os
import sqlite3
import sys
import threading
import time

DEFAULT_DB_NAME = "fitness.db"

# ---------------------------------------------------------------------------
# Connection management
# ---------------------------------------------------------------------------

# Absolute path of the database currently in use.
_db_path = None

# One connection per thread (see module docstring).
_local = threading.local()

# Serializes write transactions across threads.
_write_lock = threading.RLock()


def set_db_path(path):
    """Point the module at a specific database file (used by tests)."""
    global _db_path
    _db_path = os.path.abspath(path) if path else None
    # Drop any connection cached for the previous path in this thread.
    conn = getattr(_local, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    _local.conn = None
    _local.path = None


def close_connection():
    """Close this thread's cached connection when its request has finished."""
    conn = getattr(_local, "conn", None)
    if conn is not None:
        conn.close()
    _local.conn = None
    _local.path = None


def get_db_path():
    """Return the database path, defaulting to <package dir>/data/fitness.db."""
    global _db_path
    if _db_path:
        return _db_path
    base = os.path.dirname(os.path.abspath(__file__))
    _db_path = os.path.join(os.path.abspath((os.environ.get("FITNESS_DATA_DIR") or os.path.join(base, "data"))), DEFAULT_DB_NAME)
    return _db_path


def _connect(path):
    conn = sqlite3.connect(path, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def get_conn():
    """Return this thread's connection, creating it on first use."""
    path = get_db_path()
    conn = getattr(_local, "conn", None)
    if conn is None or getattr(_local, "path", None) != path:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        os.makedirs(os.path.dirname(path), exist_ok=True)
        conn = _connect(path)
        _local.conn = conn
        _local.path = path
    return conn


class _WriteTx(object):
    """Context manager: exclusive write transaction.

        with write_tx() as conn:
            conn.execute(...)
    """

    def __enter__(self):
        _write_lock.acquire()
        self.conn = get_conn()
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.conn.commit()
            else:
                self.conn.rollback()
        finally:
            _write_lock.release()
        return False


def write_tx():
    return _WriteTx()


def query(sql, params=()):
    """Run a read-only query on this thread's connection."""
    return get_conn().execute(sql, params).fetchall()


def query_one(sql, params=()):
    return get_conn().execute(sql, params).fetchone()


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username     TEXT PRIMARY KEY,
    hash         TEXT,
    salt         TEXT,
    created      REAL,
    display_name TEXT,
    role         TEXT,
    coach        TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    token    TEXT PRIMARY KEY,
    username TEXT,
    expires  REAL
);

CREATE TABLE IF NOT EXISTS invites (
    code     TEXT PRIMARY KEY,
    coach    TEXT,
    created  REAL,
    expires  REAL,
    used_by  TEXT,
    used_at  REAL
);

CREATE TABLE IF NOT EXISTS templates (
    id            TEXT PRIMARY KEY,
    title         TEXT,
    split_name    TEXT,
    description   TEXT,
    is_system     INTEGER,
    workouts_json TEXT,
    created       REAL,
    coach         TEXT
);

CREATE TABLE IF NOT EXISTS user_states (
    username   TEXT PRIMARY KEY,
    state_json TEXT,
    version    INTEGER DEFAULT 1,
    updated_at REAL
);

CREATE TABLE IF NOT EXISTS weekly_history (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT,
    week_start     TEXT,
    completed_days INTEGER,
    weight         REAL,
    bf             REAL,
    muscle_kg      REAL,
    whr            REAL,
    recorded_at    REAL
);

CREATE INDEX IF NOT EXISTS idx_sessions_user   ON sessions(username);
CREATE INDEX IF NOT EXISTS idx_invites_coach   ON invites(coach);
CREATE INDEX IF NOT EXISTS idx_templates_coach ON templates(coach);
CREATE INDEX IF NOT EXISTS idx_history_user    ON weekly_history(username, week_start);
"""


def init_db(db_path=None):
    """Create the schema if needed. Returns the database path in use."""
    if db_path:
        set_db_path(db_path)
    path = get_db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with write_tx() as conn:
        conn.executescript(SCHEMA)
    return path


def _table_count(conn, table):
    row = conn.execute("SELECT COUNT(*) AS n FROM %s" % table).fetchone()
    return int(row["n"]) if row else 0


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except Exception as e:
        print("[migrate_from_json] failed reading %s: %s" % (path, e), file=sys.stderr)
        return None


# ---------------------------------------------------------------------------
# JSON -> SQLite migration
# ---------------------------------------------------------------------------

def migrate_from_json(state_dir, db_path=None):
    """Import legacy JSON files into SQLite.

    Idempotent: a table is only populated when it is still empty, and every
    insert uses INSERT OR IGNORE so re-running can never duplicate a row.
    Returns a dict of per-table imported row counts.
    """
    if db_path:
        set_db_path(db_path)
    init_db()

    state_dir = os.path.abspath(state_dir)
    imported = {"users": 0, "sessions": 0, "invites": 0,
                "templates": 0, "user_states": 0}

    users_json = _read_json(os.path.join(state_dir, "users.json"))
    sessions_json = _read_json(os.path.join(state_dir, "sessions.json"))
    invites_json = _read_json(os.path.join(state_dir, "invites.json"))
    templates_json = _read_json(os.path.join(state_dir, "templates.json"))

    state_files = {}
    if os.path.isdir(state_dir):
        for name in sorted(os.listdir(state_dir)):
            if name.startswith("state_") and name.endswith(".json"):
                uname = name[len("state_"):-len(".json")]
                payload = _read_json(os.path.join(state_dir, name))
                if isinstance(payload, dict):
                    state_files[uname] = payload

    with write_tx() as conn:
        # ---- users ----
        if isinstance(users_json, dict) and _table_count(conn, "users") == 0:
            for username, u in users_json.items():
                if not isinstance(u, dict):
                    continue
                conn.execute(
                    "INSERT OR IGNORE INTO users"
                    " (username, hash, salt, created, display_name, role, coach)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (username, u.get("hash"), u.get("salt"),
                     float(u.get("created") or 0.0),
                     u.get("display_name") or username,
                     u.get("role") or "user",
                     u.get("coach")),
                )
                imported["users"] += 1

        # ---- sessions ----
        if isinstance(sessions_json, dict) and _table_count(conn, "sessions") == 0:
            now = time.time()
            for token, s in sessions_json.items():
                if not isinstance(s, dict):
                    continue
                if float(s.get("expires") or 0) <= now:
                    continue  # drop already-expired tokens
                conn.execute(
                    "INSERT OR IGNORE INTO sessions (token, username, expires)"
                    " VALUES (?,?,?)",
                    (token, s.get("username"), float(s.get("expires") or 0)),
                )
                imported["sessions"] += 1

        # ---- invites ----
        if isinstance(invites_json, dict) and _table_count(conn, "invites") == 0:
            for code, inv in invites_json.items():
                if not isinstance(inv, dict):
                    continue
                conn.execute(
                    "INSERT OR IGNORE INTO invites"
                    " (code, coach, created, expires, used_by, used_at)"
                    " VALUES (?,?,?,?,?,?)",
                    (code, inv.get("coach"), float(inv.get("created") or 0),
                     float(inv.get("expires") or 0),
                     inv.get("used_by"),
                     inv.get("used_at")),
                )
                imported["invites"] += 1

        # ---- templates ({coach: [template, ...]}) ----
        if isinstance(templates_json, dict) and _table_count(conn, "templates") == 0:
            for coach, tpl_list in templates_json.items():
                if not isinstance(tpl_list, list):
                    continue
                for tpl in tpl_list:
                    if not isinstance(tpl, dict) or not tpl.get("id"):
                        continue
                    conn.execute(
                        "INSERT OR IGNORE INTO templates"
                        " (id, title, split_name, description, is_system,"
                        "  workouts_json, created, coach)"
                        " VALUES (?,?,?,?,?,?,?,?)",
                        (str(tpl.get("id")), tpl.get("title"),
                         tpl.get("splitName"), tpl.get("description"),
                         1 if tpl.get("is_system") else 0,
                         json.dumps(tpl.get("workouts") or []),
                         float(tpl.get("created_at") or 0),
                         coach),
                    )
                    imported["templates"] += 1

        # ---- per-user state ----
        if state_files and _table_count(conn, "user_states") == 0:
            for username, payload in state_files.items():
                updated_at = payload.get("_updated_at")
                try:
                    updated_at = float(updated_at) if updated_at else time.time()
                except (TypeError, ValueError):
                    updated_at = time.time()
                payload.pop("_version", None)
                payload.pop("_updated_at", None)
                conn.execute(
                    "INSERT OR IGNORE INTO user_states"
                    " (username, state_json, version, updated_at) VALUES (?,?,?,?)",
                    (username, json.dumps(payload), 1, updated_at),
                )
                imported["user_states"] += 1

    print("[migrate_from_json] imported: %s" % imported, file=sys.stderr)
    return imported


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

def get_users():
    """Return {username: {hash, salt, created, display_name, role, coach}}."""
    users = {}
    for row in query("SELECT * FROM users"):
        entry = {
            "hash": row["hash"],
            "salt": row["salt"],
            "created": row["created"],
            "display_name": row["display_name"],
        }
        if row["role"]:
            entry["role"] = row["role"]
        if row["coach"]:
            entry["coach"] = row["coach"]
        users[row["username"]] = entry
    return users


def get_user(username):
    users = get_users()
    return users.get(username)


def write_users(users_data):
    """Replace the whole users table with the supplied mapping."""
    if not isinstance(users_data, dict):
        raise ValueError("users_data must be a dict")
    with write_tx() as conn:
        conn.execute("DELETE FROM users")
        for username, u in users_data.items():
            if not isinstance(u, dict):
                continue
            conn.execute(
                "INSERT INTO users"
                " (username, hash, salt, created, display_name, role, coach)"
                " VALUES (?,?,?,?,?,?,?)",
                (username, u.get("hash"), u.get("salt"),
                 float(u.get("created") or 0.0),
                 u.get("display_name") or username,
                 u.get("role") or "user",
                 u.get("coach")),
            )


def delete_user(username):
    with write_tx() as conn:
        conn.execute("DELETE FROM users WHERE username=?", (username,))


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------

def get_sessions():
    """Return {token: {username, expires}}, pruning expired rows."""
    now = time.time()
    with write_tx() as conn:
        conn.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
        rows = conn.execute("SELECT * FROM sessions").fetchall()
    return {r["token"]: {"username": r["username"], "expires": r["expires"]}
            for r in rows}


def save_sessions(sessions):
    """Replace the whole sessions table with the supplied mapping."""
    if not isinstance(sessions, dict):
        raise ValueError("sessions must be a dict")
    with write_tx() as conn:
        conn.execute("DELETE FROM sessions")
        for token, s in sessions.items():
            if not isinstance(s, dict):
                continue
            conn.execute(
                "INSERT OR REPLACE INTO sessions (token, username, expires)"
                " VALUES (?,?,?)",
                (token, s.get("username"), float(s.get("expires") or 0)),
            )


def delete_session(token):
    with write_tx() as conn:
        conn.execute("DELETE FROM sessions WHERE token=?", (token,))


def delete_sessions_for_user(username):
    with write_tx() as conn:
        cur = conn.execute("DELETE FROM sessions WHERE username=?", (username,))
        return cur.rowcount


# ---------------------------------------------------------------------------
# Invites
# ---------------------------------------------------------------------------

def get_invites():
    """Return {code: {coach, created, expires, used_by, used_at, ...}}."""
    invites = {}
    for row in query("SELECT * FROM invites"):
        invites[row["code"]] = {
            "coach": row["coach"],
            "created": row["created"],
            "used_by": row["used_by"],
            "used_at": row["used_at"],
            "expires": row["expires"],
            "max_uses": 1,
            "revoked": row["expires"] == 0,
        }
    return invites


def write_invites(invites_data):
    """Replace the whole invites table with the supplied mapping."""
    if not isinstance(invites_data, dict):
        raise ValueError("invites_data must be a dict")
    with write_tx() as conn:
        conn.execute("DELETE FROM invites")
        for code, inv in invites_data.items():
            if not isinstance(inv, dict):
                continue
            conn.execute(
                "INSERT INTO invites"
                " (code, coach, created, expires, used_by, used_at)"
                " VALUES (?,?,?,?,?,?)",
                (code, inv.get("coach"), float(inv.get("created") or 0),
                 0 if inv.get("revoked") else float(inv.get("expires") or 0), inv.get("used_by"),
                 inv.get("used_at")),
            )


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------

def _template_row_to_obj(row):
    return {
        "id": row["id"],
        "title": row["title"],
        "splitName": row["split_name"] or "",
        "description": row["description"] or "",
        "workouts": json.loads(row["workouts_json"] or "[]"),
        "created_by": row["coach"],
        "created_at": row["created"],
        "is_system": bool(row["is_system"]),
    }


def get_templates():
    """Return {coach: [template, ...]}."""
    out = {}
    for row in query("SELECT * FROM templates ORDER BY created ASC"):
        coach = row["coach"] or ""
        out.setdefault(coach, []).append(_template_row_to_obj(row))
    return out


def write_templates(templates_data):
    """Replace the whole templates table with the supplied mapping."""
    if not isinstance(templates_data, dict):
        raise ValueError("templates_data must be a dict")
    with write_tx() as conn:
        conn.execute("DELETE FROM templates")
        for coach, tpl_list in templates_data.items():
            if not isinstance(tpl_list, list):
                continue
            for tpl in tpl_list:
                if not isinstance(tpl, dict) or not tpl.get("id"):
                    continue
                conn.execute(
                    "INSERT OR REPLACE INTO templates"
                    " (id, title, split_name, description, is_system,"
                    "  workouts_json, created, coach)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (str(tpl.get("id")), tpl.get("title"), tpl.get("splitName"),
                     tpl.get("description"), 1 if tpl.get("is_system") else 0,
                     json.dumps(tpl.get("workouts") or []),
                     float(tpl.get("created_at") or time.time()), coach),
                )


# ---------------------------------------------------------------------------
# Per-user state
# ---------------------------------------------------------------------------

def get_state(username):
    """Return the user's state dict (with _version/_updated_at), or None."""
    row = query_one("SELECT state_json, version, updated_at FROM user_states"
                    " WHERE username=?", (username,))
    if not row:
        return None
    try:
        state = json.loads(row["state_json"] or "{}")
    except Exception as e:
        print("[get_state] corrupt state for %s: %s" % (username, e), file=sys.stderr)
        return None
    if not isinstance(state, dict):
        state = {}
    state["_version"] = int(row["version"] or 1)
    state["_updated_at"] = float(row["updated_at"] or 0)
    return state


def get_state_version(username):
    row = query_one("SELECT version FROM user_states WHERE username=?", (username,))
    return int(row["version"]) if row else 0


def save_state(username, state_data, version=None):
    """Persist a user's state. Bumps the version and stamps updated_at.

    `_version` / `_updated_at` keys inside state_data are treated as metadata:
    they are stripped from the stored JSON, and an incoming `_updated_at`
    (the client's local modification time) is folded into the stored
    timestamp so last-write-wins comparisons stay monotonic.
    """
    if not isinstance(state_data, dict):
        raise ValueError("state_data must be a dict")
    payload = dict(state_data)
    incoming_updated = payload.pop("_updated_at", None)
    payload.pop("_version", None)

    with write_tx() as conn:
        row = conn.execute("SELECT version FROM user_states WHERE username=?",
                           (username,)).fetchone()
        cur_version = int(row["version"]) if row else 0
        new_version = int(version) if version is not None else cur_version + 1
        try:
            incoming_updated = float(incoming_updated or 0)
        except (TypeError, ValueError):
            incoming_updated = 0.0
        updated_at = max(time.time(), incoming_updated)
        conn.execute(
            "INSERT INTO user_states (username, state_json, version, updated_at)"
            " VALUES (?,?,?,?)"
            " ON CONFLICT(username) DO UPDATE SET"
            "   state_json=excluded.state_json,"
            "   version=excluded.version,"
            "   updated_at=excluded.updated_at",
            (username, json.dumps(payload, ensure_ascii=False),
             new_version, updated_at),
        )
    return new_version, updated_at


def delete_state(username):
    with write_tx() as conn:
        conn.execute("DELETE FROM user_states WHERE username=?", (username,))


def list_state_usernames():
    return [r["username"] for r in query("SELECT username FROM user_states")]


# ---------------------------------------------------------------------------
# Weekly history
# ---------------------------------------------------------------------------

def record_weekly_history(username, week_start, completed_days,
                          weight=None, bf=None, muscle_kg=None, whr=None):
    """Insert one weekly rollover record. Returns the new row id."""
    def _f(v):
        try:
            return float(v) if v is not None and v != "" else None
        except (TypeError, ValueError):
            return None

    with write_tx() as conn:
        cur = conn.execute(
            "INSERT INTO weekly_history"
            " (username, week_start, completed_days, weight, bf, muscle_kg, whr,"
            "  recorded_at) VALUES (?,?,?,?,?,?,?,?)",
            (username, week_start, int(completed_days or 0), _f(weight), _f(bf),
             _f(muscle_kg), _f(whr), time.time()),
        )
        return cur.lastrowid


def get_weekly_history(username, limit=None):
    sql = ("SELECT * FROM weekly_history WHERE username=?"
           " ORDER BY week_start DESC, id DESC")
    params = [username]
    if limit:
        sql += " LIMIT ?"
        params.append(int(limit))
    return [dict(r) for r in query(sql, tuple(params))]


# ---------------------------------------------------------------------------
# Week key + rollover
# ---------------------------------------------------------------------------

def current_week_key(now_ts=None):
    """Return the week key ('YYYY-MM-DD') of the current Monday.

    The key mirrors the browser helper getWeekStart() in index.html, which
    takes local midnight of the current Monday and renders it as a UTC date
    (Date.prototype.toISOString). Both sides therefore agree on the week
    boundary and no spurious rollover is triggered on load.
    """
    now = datetime.datetime.fromtimestamp(
        time.time() if now_ts is None else float(now_ts))
    monday = (now - datetime.timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0)
    return monday.astimezone(datetime.timezone.utc).strftime("%Y-%m-%d")


def _check_is_done(checks, workout_id, index):
    """A check may be stored flat ('workoutId_index': True) or nested."""
    if not isinstance(checks, dict):
        return False
    val = checks.get("%s_%s" % (workout_id, index))
    if val is None:
        val = checks.get("%s_%d" % (workout_id, index))
    if val is not None:
        return bool(val)
    nested = checks.get(workout_id)
    if isinstance(nested, dict):
        for key in (index, str(index)):
            if key in nested:
                return bool(nested[key])
    return False


def count_completed_days(state_dict):
    """Count workout days whose prescribed exercises are all checked.

    A day counts as completed only when every prescribed exercise of that
    workout is checked; a workout without exercises never counts.
    """
    if not isinstance(state_dict, dict):
        return 0
    program = state_dict.get("program")
    workouts = program.get("workouts") if isinstance(program, dict) else None
    if not isinstance(workouts, list):
        workouts = []
    checks = state_dict.get("checks") or {}
    completed = 0
    for w in workouts:
        if not isinstance(w, dict):
            continue
        wid = w.get("id")
        exercises = w.get("exercises")
        if not wid or not isinstance(exercises, list) or not exercises:
            continue
        if program.get('schemaVersion') == 2:
            # New programs use identity-bound keys; legacy position checks are never evidence.
            location = state_dict.get('trainingLocation') or (program.get('intake') or {}).get('location') or 'gym'
            rotation_index = 0
            try:
                start = datetime.datetime.fromisoformat(program['startDate'].replace('Z', '+00:00'))
                elapsed = datetime.datetime.now(datetime.timezone.utc) - start
                rotation_index = max(0, elapsed.days) // 56
            except (KeyError, ValueError, TypeError):
                pass
            def selected_done(i, ex):
                variants = (program.get('rotations') or {}).get(f'{wid}_{i}')
                if variants:
                    ex = variants[rotation_index % len(variants)]
                identity = '|'.join(str(ex.get(k) or '') for k in ('name', 'equipmentId', 'ss', 'ssEquipmentId'))
                return bool(checks.get(f'{wid}_{i}::{location}::{identity}'))
            done = all(selected_done(i, ex) for i, ex in enumerate(exercises))
        else:
            done = all(_check_is_done(checks, wid, i) for i in range(len(exercises)))
        if done:
            completed += 1
    return completed


def check_and_apply_weekly_rollover(username, state_dict):
    """Close out a stale week and reset the tracker for the current one.

    Returns (state_dict, rolled_over). A rollover only happens when the
    stored weekStart is strictly older than the current Monday. Completed
    days are archived into state['history'] and the weekly_history table
    before the tracker is cleared.
    """
    if not isinstance(state_dict, dict):
        state_dict = {}

    current = current_week_key()
    stored = state_dict.get("weekStart")

    # No week recorded yet: adopt the current week, nothing to archive.
    if not stored:
        state_dict["weekStart"] = current
        state_dict["_updated_at"] = time.time()
        return state_dict, False

    # Same week (or a future/unknown key): nothing to do.
    if str(stored) >= current:
        return state_dict, False

    completed = count_completed_days(state_dict)
    stats = state_dict.get("stats") or {}
    if not isinstance(stats, dict):
        stats = {}

    if completed > 0:
        entry = {
            "weekStart": stored,
            "completed": completed,
            "weight": stats.get("weight"),
            "bf": stats.get("bf"),
            "muscleKg": stats.get("muscleKg"),
            "whr": stats.get("whr"),
        }
        history = state_dict.get("history")
        if not isinstance(history, list):
            history = []
        replaced = False
        for i, h in enumerate(history):
            if isinstance(h, dict) and h.get("weekStart") == stored:
                history[i] = entry
                replaced = True
                break
        if not replaced:
            history.append(entry)
        state_dict["history"] = history

        try:
            record_weekly_history(
                username, stored, completed,
                weight=stats.get("weight"), bf=stats.get("bf"),
                muscle_kg=stats.get("muscleKg"), whr=stats.get("whr"))
        except Exception as e:
            print("[rollover] weekly_history insert failed for %s: %s"
                  % (username, e), file=sys.stderr)

    # Reset the tracker for the fresh week.
    state_dict["checks"] = {}
    cardio = state_dict.get("cardio")
    if isinstance(cardio, dict):
        treadmill = cardio.get("treadmill")
        if isinstance(treadmill, dict):
            treadmill["done"] = False
        else:
            cardio["treadmill"] = {"done": False}
        bike = cardio.get("bike")
        if isinstance(bike, dict):
            bike["done"] = False
        else:
            cardio["bike"] = {"done": False}

    state_dict["weekStart"] = current
    state_dict["_updated_at"] = time.time()
    return state_dict, True
