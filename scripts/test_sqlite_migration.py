#!/usr/bin/env python3
"""
Zero-install validation contract for the Fitness Dashboard SQLite migration.

Run:  python3 scripts/test_sqlite_migration.py
Exit: 0 when every check passes, 1 otherwise.

No third-party dependencies: sqlite3 / json / tempfile / py_compile only.
All fixtures are synthetic and all writes use TMPDIR.
"""

import datetime
import json
import os
import py_compile
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_DIR)

import db  # noqa: E402  (path set above)

FAILURES = []
CHECKS = [0]


def check(label, condition, detail=""):
    CHECKS[0] += 1
    if condition:
        print("  PASS  %s" % label)
    else:
        FAILURES.append("%s%s" % (label, (" -> " + detail) if detail else ""))
        print("  FAIL  %s%s" % (label, (" -> " + detail) if detail else ""))


def section(title):
    print("\n== %s ==" % title)


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# 1. Syntax check
# ---------------------------------------------------------------------------

def test_syntax():
    section("1. Syntax check (python3 -m py_compile server.py db.py)")
    result = subprocess.run(
        [sys.executable, "-m", "py_compile", "server.py", "db.py"],
        cwd=PROJECT_DIR, capture_output=True, text=True)
    check("py_compile server.py db.py", result.returncode == 0,
          (result.stderr or "").strip())


# ---------------------------------------------------------------------------
# 2. Migration from JSON fixtures (synthetic fixtures)
# ---------------------------------------------------------------------------

def test_migration(tmp):
    section("2. JSON -> SQLite migration")
    state_dir = os.path.join(tmp, "data")
    os.makedirs(state_dir, exist_ok=True)

    # Deliberately generated fixtures; never read runtime data.
    fixtures = {
        "users.json": {"synthetic_client": {"hash": "fixture-digest", "salt": "fixture-salt", "created": 1, "display_name": "Synthetic Client", "role": "user", "coach": "synthetic_coach"}},
        "sessions.json": {"fixture-session": {"username": "synthetic_client", "expires": time.time() + 3600}},
        "invites.json": {"FIXTURE1": {"coach": "synthetic_coach", "created": 1, "expires": time.time() + 3600}},
        "templates.json": {"synthetic_coach": [{"id": "fixture", "title": "Synthetic template", "workouts": []}]},
        "state_synthetic_client.json": {"checks": {}, "stats": {"weight": 60}},
    }
    for name, payload in fixtures.items():
        with open(os.path.join(state_dir, name), "w", encoding="utf-8") as stream:
            json.dump(payload, stream)
    state_json = {"synthetic_client": fixtures["state_synthetic_client.json"]}

    db_file = os.path.join(tmp, "fitness.db")
    db.set_db_path(db_file)
    db.init_db()
    imported = db.migrate_from_json(state_dir, db_file)

    # --- tables exist ---
    conn = sqlite3.connect(db_file)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    for t in ("users", "sessions", "invites", "templates", "user_states",
              "weekly_history"):
        check("table '%s' exists" % t, t in tables)

    # --- users match users.json ---
    users_json = load_json(os.path.join(state_dir, "users.json"))
    users_db = db.get_users()
    check("users row count == users.json (%d)" % len(users_json),
          len(users_db) == len(users_json),
          "db=%d json=%d" % (len(users_db), len(users_json)))
    for uname, u in users_json.items():
        got = users_db.get(uname)
        ok = (got and got.get("hash") == u.get("hash")
              and got.get("salt") == u.get("salt")
              and abs(float(got.get("created", 0)) - float(u.get("created", 0))) < 0.001
              and got.get("display_name") == u.get("display_name")
              and got.get("role", "user") == u.get("role", "user")
              and got.get("coach") == u.get("coach"))
        check("user '%s' round-trips exactly" % uname, ok, str(got))

    # --- sessions match (non-expired only) ---
    sessions_json = load_json(os.path.join(state_dir, "sessions.json"))
    expected_sessions = {k: v for k, v in sessions_json.items()
                         if isinstance(v, dict) and v.get("expires", 0) > time.time()}
    sessions_db = db.get_sessions()
    check("sessions row count == live sessions.json entries (%d)" % len(expected_sessions),
          len(sessions_db) == len(expected_sessions),
          "db=%d json=%d" % (len(sessions_db), len(expected_sessions)))
    for token, s in expected_sessions.items():
        got = sessions_db.get(token)
        check("session '%s...' -> %s" % (token[:8], s.get("username")),
              got and got.get("username") == s.get("username"))

    # --- invites match ---
    invites_json = load_json(os.path.join(state_dir, "invites.json"))
    invites_db = db.get_invites()
    check("invites row count == invites.json (%d)" % len(invites_json),
          len(invites_db) == len(invites_json),
          "db=%d json=%d" % (len(invites_db), len(invites_json)))
    for code, inv in invites_json.items():
        got = invites_db.get(code)
        check("invite '%s' round-trips (coach/used_by)" % code,
              got and got.get("coach") == inv.get("coach")
              and got.get("used_by") == inv.get("used_by"))

    # --- templates match ---
    templates_json = load_json(os.path.join(state_dir, "templates.json"))
    expected_tpl = sum(len(v) for v in templates_json.values() if isinstance(v, list))
    templates_db = db.get_templates()
    got_tpl = sum(len(v) for v in templates_db.values())
    check("templates row count == templates.json (%d)" % expected_tpl,
          got_tpl == expected_tpl, "db=%d json=%d" % (got_tpl, expected_tpl))

    # --- user states match state_*.json ---
    check("user_states row count == state_*.json files (%d)" % len(state_json),
          len(db.list_state_usernames()) == len(state_json),
          "db=%d files=%d" % (len(db.list_state_usernames()), len(state_json)))
    for uname, payload in state_json.items():
        stored = db.get_state(uname)
        expected = dict(payload)
        expected.pop("_version", None)
        expected.pop("_updated_at", None)
        check("state '%s' round-trips exactly" % uname,
              stored is not None and {k: v for k, v in stored.items()
                                      if not k.startswith("_")} == expected,
              "keys differ")

    # --- idempotency: a second migration must not duplicate anything ---
    before = {t: conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
              for t in ("users", "sessions", "invites", "templates", "user_states")}
    db.migrate_from_json(state_dir, db_file)
    after = {t: conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
             for t in ("users", "sessions", "invites", "templates", "user_states")}
    check("re-running migration duplicates nothing", before == after,
          "%s != %s" % (before, after))
    check("migration reported imported counts", all(k in imported for k in before))
    conn.close()


# ---------------------------------------------------------------------------
# 3. Sessions and state read/write
# ---------------------------------------------------------------------------

def test_sessions_and_state(tmp):
    section("3. Session lookup and state read/write")
    db_file = os.path.join(tmp, "rw.db")
    db.set_db_path(db_file)
    db.init_db()

    # --- sessions ---
    now = time.time()
    db.save_sessions({
        "tok_live": {"username": "synthetic_client", "expires": now + 3600},
        "tok_dead": {"username": "synthetic_client", "expires": now - 10},
    })
    live = db.get_sessions()
    check("live session is readable", live.get("tok_live", {}).get("username") == "synthetic_client")
    check("expired session is pruned", "tok_dead" not in live)
    check("delete_sessions_for_user removes the user's tokens",
          db.delete_sessions_for_user("synthetic_client") == 1 and db.get_sessions() == {})

    # --- state write/read with versioning ---
    db.save_state("synthetic_client", {"weekStart": "2026-10-11", "checks": {}, "stats": {"weight": 70}})
    first = db.get_state("synthetic_client")
    check("state is readable", first is not None and first.get("stats", {}).get("weight") == 70)
    check("state carries _version", isinstance(first.get("_version"), int) and first["_version"] >= 1)
    check("state carries _updated_at", isinstance(first.get("_updated_at"), float)
          and first["_updated_at"] > 0)
    check("metadata is not nested inside the stored JSON",
          db.query_one("SELECT state_json FROM user_states WHERE username='synthetic_client'")["state_json"].find("_version") == -1)

    v1 = first["_version"]
    db.save_state("synthetic_client", dict(first, stats={"weight": 71}))
    second = db.get_state("synthetic_client")
    check("version increments on each write", second["_version"] == v1 + 1,
          "v1=%s v2=%s" % (v1, second["_version"]))
    check("updated_at is monotonic",
          second["_updated_at"] >= first["_updated_at"])
    check("write persists the new value", second["stats"]["weight"] == 71)
    check("missing user returns None", db.get_state("nobody") is None)
    check("delete_state removes the row",
          (db.delete_state("synthetic_client") is None) and db.get_state("synthetic_client") is None)

    # --- invites round-trip (used by the coach invite flow) ---
    now = time.time()
    db.write_invites({"ABC12345": {"coach": "synthetic_coach", "created": now,
                                   "expires": now + 604800, "used_by": None,
                                   "used_at": None, "max_uses": 1, "revoked": False}})
    inv = db.get_invites().get("ABC12345")
    check("invite round-trips through write_invites/get_invites",
          inv and inv["coach"] == "synthetic_coach" and inv["used_by"] is None
          and abs(inv["expires"] - (now + 604800)) < 1)

    # --- templates round-trip (coach -> [template, ...]) ---
    tpl = {"id": "tpl_test_1", "title": "Test Split", "splitName": "UL 4x",
           "description": "desc", "is_system": False, "created_by": "synthetic_coach",
           "created_at": now,
           "workouts": [{"id": "w1", "name": "Upper A",
                         "exercises": [{"name": "Bench", "sets": 4, "reps": "6-8"}]}]}
    db.write_templates({"synthetic_coach": [tpl]})
    got = db.get_templates().get("synthetic_coach", [])
    check("templates round-trip under the coach key",
          len(got) == 1 and got[0]["id"] == "tpl_test_1")
    check("template workouts JSON round-trips",
          got and got[0]["workouts"][0]["exercises"][0]["name"] == "Bench")
    check("template metadata round-trips (splitName/created_by/is_system)",
          got and got[0]["splitName"] == "UL 4x" and got[0]["created_by"] == "synthetic_coach"
          and got[0]["is_system"] is False)


# ---------------------------------------------------------------------------
# 4. Weekly rollover
# ---------------------------------------------------------------------------

def _state(week_start, workout_ids, exercises=5, done_workouts=0):
    workouts = []
    checks = {}
    for i, wid in enumerate(workout_ids):
        workouts.append({"id": wid, "name": wid,
                         "exercises": [{"name": "ex%d" % j} for j in range(exercises)]})
        if i < done_workouts:
            for j in range(exercises):
                checks["%s_%d" % (wid, j)] = True
    return {
        "weekStart": week_start,
        "program": {"workouts": workouts},
        "checks": checks,
        "stats": {"weight": 70, "bf": 16, "muscleKg": 58.8, "whr": 0.88},
        "history": [],
        "cardio": {"treadmill": {"done": True, "incline": "6"},
                   "bike": {"done": True, "avgHr": "120"}},
    }


def test_rollover(tmp):
    section("4. Server-side weekly rollover")
    db_file = os.path.join(tmp, "rollover.db")
    db.set_db_path(db_file)
    db.init_db()

    current = db.current_week_key()
    # Week key must mirror the browser helper (local Monday midnight -> UTC).
    now = datetime.datetime.now()
    monday = (now - datetime.timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0)
    expected_key = monday.astimezone(datetime.timezone.utc).strftime("%Y-%m-%d")
    check("current_week_key matches the client week convention (%s)" % expected_key,
          current == expected_key)

    old_week = (monday - datetime.timedelta(days=7)).astimezone(
        datetime.timezone.utc).strftime("%Y-%m-%d")

    # --- completed-day counting ---
    st = _state(current, ["w1", "w2", "w3"], done_workouts=2)
    check("count_completed_days counts fully checked workouts (2)",
          db.count_completed_days(st) == 2, str(db.count_completed_days(st)))
    st_partial = _state(current, ["w1", "w2"], exercises=3)
    st_partial["checks"] = {"w1_0": True, "w1_1": True}  # one exercise missing
    check("partially checked day does not count",
          db.count_completed_days(st_partial) == 0)
    st_nested = _state(current, ["w1"], exercises=2)
    st_nested["checks"] = {"w1": {0: True, "1": True}}
    check("nested check maps are counted too",
          db.count_completed_days(st_nested) == 1)

    # --- same week: no rollover ---
    same = _state(current, ["w1"], done_workouts=1)
    out, rolled = db.check_and_apply_weekly_rollover("synthetic_client", same)
    check("current week is not rolled over", rolled is False)
    check("current week keeps its checks", out["checks"] == same["checks"])

    # --- stale week with completed days: full rollover ---
    stale = _state(old_week, ["w1", "w2", "w3"], done_workouts=2)
    out, rolled = db.check_and_apply_weekly_rollover("synthetic_client", stale)
    check("stale week triggers a rollover", rolled is True)
    check("checks are reset", out["checks"] == {})
    check("weekStart moves to the current week", out["weekStart"] == current)
    check("_updated_at is refreshed", out.get("_updated_at", 0) > 0)
    check("cardio treadmill flag is reset", out["cardio"]["treadmill"]["done"] is False)
    check("cardio bike flag is reset", out["cardio"]["bike"]["done"] is False)
    entry = out["history"][-1] if out["history"] else {}
    check("history entry archived with completed=2",
          entry.get("weekStart") == old_week and entry.get("completed") == 2,
          str(entry))
    check("history entry carries the scan metrics",
          entry.get("weight") == 70 and entry.get("bf") == 16
          and entry.get("muscleKg") == 58.8 and entry.get("whr") == 0.88)

    # persisted rollover + weekly_history row
    db.save_state("synthetic_client", out)
    rows = db.get_weekly_history("synthetic_client")
    check("weekly_history row written",
          len(rows) == 1 and rows[0]["week_start"] == old_week
          and rows[0]["completed_days"] == 2,
          str(rows))
    check("weekly_history row keeps weight/bf/muscle/whr",
          rows[0]["weight"] == 70 and rows[0]["bf"] == 16
          and rows[0]["muscle_kg"] == 58.8 and rows[0]["whr"] == 0.88)

    # --- stale week with nothing completed: rollover, no history noise ---
    empty = _state(old_week, ["w1", "w2"], done_workouts=0)
    out2, rolled2 = db.check_and_apply_weekly_rollover("synthetic_other", empty)
    check("stale week with zero completed days still rolls over", rolled2 is True)
    check("zero-completion rollover writes no history entry", out2["history"] == [])
    check("zero-completion rollover writes no weekly_history row",
          db.get_weekly_history("synthetic_other") == [])

    # --- rollover is idempotent (a second call is a no-op) ---
    out3, rolled3 = db.check_and_apply_weekly_rollover("synthetic_client", out)
    check("second rollover check is a no-op", rolled3 is False and out3["checks"] == {})

    # --- a state with no weekStart adopts the current week ---
    fresh = {"checks": {}}
    out4, rolled4 = db.check_and_apply_weekly_rollover("newbie", fresh)
    check("state without weekStart adopts the current week",
          rolled4 is False and out4["weekStart"] == current)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def run_checks():
    print("Fitness Dashboard - SQLite migration validation")
    print("project: %s" % PROJECT_DIR)
    test_syntax()

    tmp = tempfile.mkdtemp(prefix="fd_sqlite_test_", dir=os.environ.get("TMPDIR"))
    try:
        test_migration(tmp)
        test_sessions_and_state(tmp)
        test_rollover(tmp)
    finally:
        db.close_connection()
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%d checks, %d failures" % (CHECKS[0], len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAILED: %s" % f)
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(run_checks())


# Include the original migration and rollover contracts in unittest discovery.
import unittest

class SQLiteRegressionTests(unittest.TestCase):
    def test_synthetic_contracts(self):
        previous = db.get_db_path()
        FAILURES.clear()
        CHECKS[0] = 0
        try:
            self.assertEqual(run_checks(), 0)
        finally:
            db.set_db_path(previous)
