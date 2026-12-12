#!/usr/bin/env python3
"""
Fitness Dashboard Backend Server
Serves static dashboard files and provides state persistence API.
Multi-user authentication with session tokens.
Coach / Master Protocol system with invite codes and client management.
"""

import os
import sys
import json
import time
import datetime
import hashlib
import secrets
import string
import urllib.parse
import urllib.request
import http.cookies
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

import db

PORT = int(os.environ.get("FITNESS_PORT", "8090"))
if not 0 <= PORT <= 65535:
    raise ValueError("FITNESS_PORT must be between 0 and 65535")
BIND_ADDR = os.environ.get("FITNESS_HOST", "127.0.0.1")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.abspath((os.environ.get("FITNESS_DATA_DIR") or os.path.join(BASE_DIR, "data")))

# SQLite database holding all persistent data (users, sessions, invites,
# templates, per-user state, weekly history).
DB_PATH = os.path.join(STATE_DIR, "fitness.db")

# Persistent session store: token -> {username, expires}
# Mirrored in the `sessions` table so sessions survive server restarts.
SESSIONS = {}
SESSION_TTL_REMEMBER = 7 * 86400  # 7 days (1 week)
SESSION_TTL_DEFAULT = 7 * 86400   # 7 days (1 week)

INVITE_TTL = 7 * 86400  # 7 days default expiry

SYSTEM_DEFAULT_TEMPLATES = [
    {
        "id": "sys_ul_4x",
        "title": "Upper / Lower 4x (Hypertrophy)",
        "splitName": "Upper/Lower 4x",
        "description": "4-day hypertrophy split balancing compound progression with target muscle volume.",
        "is_system": True,
        "workouts": [
            {
                "id": "workout_a",
                "name": "Upper A",
                "day": "Monday",
                "subtitle": "Chest & Horizontal Pull",
                "exercises": [
                    {"name": "Barbell Bench Press", "sets": 4, "reps": "6-8", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Chest Supported Row", "sets": 4, "reps": "8-10", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Overhead Dumbbell Press", "sets": 3, "reps": "8-10", "rir": "1-2", "load": "", "type": "compound"},
                    {"name": "Incline Dumbbell Fly", "sets": 3, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"},
                    {"name": "Triceps Rope Pushdown", "sets": 3, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"},
                    {"name": "Incline Dumbbell Curl", "sets": 3, "reps": "10-12", "rir": "1", "load": "", "type": "isolation"}
                ],
                "rest": "Rest: 2 min compounds | 60-90s isolations"
            },
            {
                "id": "workout_b",
                "name": "Lower A",
                "day": "Tuesday",
                "subtitle": "Quad Dominant & Calves",
                "exercises": [
                    {"name": "Barbell Back Squat", "sets": 4, "reps": "6-8", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Romanian Deadlift", "sets": 3, "reps": "8-10", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Leg Press", "sets": 3, "reps": "10-12", "rir": "1-2", "load": "", "type": "compound"},
                    {"name": "Seated Leg Curl", "sets": 3, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"},
                    {"name": "Standing Calf Raise", "sets": 4, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"}
                ],
                "rest": "Rest: 2-3 min compounds | 60-90s isolations"
            },
            {
                "id": "workout_c",
                "name": "Upper B",
                "day": "Thursday",
                "subtitle": "Shoulders & Vertical Pull",
                "exercises": [
                    {"name": "Incline Barbell Bench Press", "sets": 4, "reps": "6-8", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Lat Pulldown (Neutral Grip)", "sets": 4, "reps": "8-10", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Dumbbell Lateral Raise", "sets": 4, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"},
                    {"name": "Cable Seated Row", "sets": 3, "reps": "10-12", "rir": "1-2", "load": "", "type": "compound"},
                    {"name": "Overhead Cable Triceps Ext", "sets": 3, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"},
                    {"name": "Barbell Biceps Curl", "sets": 3, "reps": "8-10", "rir": "1", "load": "", "type": "isolation"}
                ],
                "rest": "Rest: 2 min compounds | 60-90s isolations"
            },
            {
                "id": "workout_d",
                "name": "Lower B",
                "day": "Friday",
                "subtitle": "Hamstring & Posterior Chain",
                "exercises": [
                    {"name": "Conventional Deadlift", "sets": 3, "reps": "5-6", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Bulgarian Split Squat", "sets": 3, "reps": "8-10", "rir": "1-2", "load": "", "type": "compound"},
                    {"name": "Leg Extension", "sets": 3, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"},
                    {"name": "Lying Leg Curl", "sets": 4, "reps": "10-12", "rir": "1", "load": "", "type": "isolation"},
                    {"name": "Hanging Leg Raise", "sets": 3, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"}
                ],
                "rest": "Rest: 2-3 min compounds | 60-90s isolations"
            }
        ]
    },
    {
        "id": "sys_ppl_3x",
        "title": "Push / Pull / Legs 3x (Classic)",
        "splitName": "PPL 3x",
        "description": "Essential 3-day split ideal for intermediate athletes with busy schedules.",
        "is_system": True,
        "workouts": [
            {
                "id": "ppl_push",
                "name": "Push (Chest, Delts, Triceps)",
                "day": "Monday",
                "subtitle": "Horizontal & Vertical Pressing",
                "exercises": [
                    {"name": "Flat Dumbbell Bench Press", "sets": 4, "reps": "8-10", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Standing Overhead Press", "sets": 3, "reps": "6-8", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Incline Dumbbell Press", "sets": 3, "reps": "10-12", "rir": "1-2", "load": "", "type": "compound"},
                    {"name": "Cable Lateral Raise", "sets": 4, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"},
                    {"name": "Triceps Rope Pushdown", "sets": 3, "reps": "10-12", "rir": "1", "load": "", "type": "isolation"}
                ],
                "rest": "Rest: 2 min compounds | 60s isolations"
            },
            {
                "id": "ppl_pull",
                "name": "Pull (Back, Rear Delts, Biceps)",
                "day": "Wednesday",
                "subtitle": "Vertical & Horizontal Pulling",
                "exercises": [
                    {"name": "Barbell Bent Over Row", "sets": 4, "reps": "6-8", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Lat Pulldown (Wide Grip)", "sets": 4, "reps": "8-10", "rir": "1-2", "load": "", "type": "compound"},
                    {"name": "Chest Supported T-Bar Row", "sets": 3, "reps": "10-12", "rir": "1-2", "load": "", "type": "compound"},
                    {"name": "Face Pull", "sets": 4, "reps": "15-20", "rir": "1", "load": "", "type": "isolation"},
                    {"name": "Hammer Curl", "sets": 3, "reps": "10-12", "rir": "1", "load": "", "type": "isolation"}
                ],
                "rest": "Rest: 2 min compounds | 60s isolations"
            },
            {
                "id": "ppl_legs",
                "name": "Legs & Core",
                "day": "Friday",
                "subtitle": "Quads, Hamstrings & Calves",
                "exercises": [
                    {"name": "Barbell Back Squat", "sets": 4, "reps": "6-8", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Romanian Deadlift", "sets": 3, "reps": "8-10", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Walking Dumbbell Lunge", "sets": 3, "reps": "10-12", "rir": "1-2", "load": "", "type": "compound"},
                    {"name": "Leg Extension", "sets": 3, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"},
                    {"name": "Standing Calf Raise", "sets": 4, "reps": "15", "rir": "1", "load": "", "type": "isolation"}
                ],
                "rest": "Rest: 2 min compounds | 60s isolations"
            }
        ]
    },
    {
        "id": "sys_fullbody_3x",
        "title": "Full Body 3x (Foundation & Strength)",
        "splitName": "Full Body 3x",
        "description": "High frequency full body stimulation. Perfect for strength building and consistent volume.",
        "is_system": True,
        "workouts": [
            {
                "id": "fb_a",
                "name": "Full Body A",
                "day": "Monday",
                "subtitle": "Squat & Push Focus",
                "exercises": [
                    {"name": "Barbell Back Squat", "sets": 3, "reps": "6-8", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Barbell Bench Press", "sets": 3, "reps": "6-8", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Chest Supported Row", "sets": 3, "reps": "8-10", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Dumbbell Lateral Raise", "sets": 3, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"},
                    {"name": "Lying Hamstring Curl", "sets": 3, "reps": "10-12", "rir": "1", "load": "", "type": "isolation"}
                ],
                "rest": "Rest: 2 min"
            },
            {
                "id": "fb_b",
                "name": "Full Body B",
                "day": "Wednesday",
                "subtitle": "Deadlift & Press Focus",
                "exercises": [
                    {"name": "Conventional Deadlift", "sets": 3, "reps": "5", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Overhead Barbell Press", "sets": 3, "reps": "6-8", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Lat Pulldown (Neutral Grip)", "sets": 3, "reps": "8-10", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Leg Press", "sets": 3, "reps": "10-12", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Triceps Rope Pushdown", "sets": 3, "reps": "12-15", "rir": "1", "load": "", "type": "isolation"}
                ],
                "rest": "Rest: 2 min"
            },
            {
                "id": "fb_c",
                "name": "Full Body C",
                "day": "Friday",
                "subtitle": "Hypertrophy & Posterior",
                "exercises": [
                    {"name": "Leg Press or Front Squat", "sets": 3, "reps": "8-10", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Incline Dumbbell Press", "sets": 3, "reps": "8-10", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Cable Seated Row", "sets": 3, "reps": "10-12", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Romanian Deadlift", "sets": 3, "reps": "8-10", "rir": "2", "load": "", "type": "compound"},
                    {"name": "Barbell Biceps Curl", "sets": 3, "reps": "10-12", "rir": "1", "load": "", "type": "isolation"}
                ],
                "rest": "Rest: 2 min"
            }
        ]
    }
]


def read_templates():
    """Read templates from SQLite as {coach: [template, ...]}."""
    try:
        return db.get_templates()
    except Exception as e:
        print(f"[read_templates error] {e}", file=sys.stderr)
    return {}


def write_templates(data):
    """Replace the templates table with the supplied {coach: [...]} mapping."""
    try:
        db.write_templates(data)
    except Exception as e:
        print(f"[write_templates error] {e}", file=sys.stderr)
        raise

# Coach registration is available only with an operator-supplied key.
COACH_REGISTRATION_KEY = os.environ.get("FITNESS_COACH_REGISTRATION_KEY", "")


def open_registration_enabled():
    """Whether clients may self-register without a coach invite.

    FITNESS_OPEN_REGISTRATION=1/0 is explicit. When unset, open registration
    is enabled only for a loopback bind address (personal local use).
    """
    raw = os.environ.get("FITNESS_OPEN_REGISTRATION", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    if raw:
        raise ValueError("FITNESS_OPEN_REGISTRATION must be 1/0, true/false, yes/no or on/off")
    return BIND_ADDR in ("127.0.0.1", "localhost", "::1")


def env_key(name):
    """Read only the explicitly named process environment variable."""
    return os.environ.get(name) if name else None


def ai_provider_chain():
    """One explicitly configured OpenAI-compatible provider; no discovery."""
    url = os.environ.get('FITNESS_AI_URL', '').strip()
    model = os.environ.get('FITNESS_AI_MODEL', '').strip()
    key = env_key('FITNESS_AI_API_KEY')
    if not any((url, model, key)):
        return []
    if not all((url, model, key)):
        raise ValueError('Set FITNESS_AI_URL, FITNESS_AI_MODEL and FITNESS_AI_API_KEY together')
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('FITNESS_AI_URL must be an HTTP(S) completion endpoint without credentials or query')
    return [{'name': 'configured', 'url': url, 'model': model, 'key_env': 'FITNESS_AI_API_KEY'}]


LAST_AI_SOURCE = 'none'
LAST_AI_MODEL = 'none'


class NoProviderRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('AI endpoint redirects are disabled')


def provider_urlopen(req, data=None, timeout=60):
    return urllib.request.build_opener(NoProviderRedirect).open(req, data=data, timeout=timeout)


def request_ai_prescription(intake):
    """Generate globally; validate once, repair once total, never persist state."""
    from prescription import prepare_intake, messages_for, validate_prescription, finalize_prescription
    try:
        clean, question = prepare_intake(intake)
        if question:
            return question, None
        messages = messages_for(clean)
    except (ValueError, TypeError) as exc:
        return None, f"Invalid intake: {exc}"

    global LAST_AI_SOURCE, LAST_AI_MODEL
    timeout = int(os.environ.get('FITNESS_AI_TIMEOUT', '60'))
    last_err = 'AI is disabled. Configure an explicit provider or use a starter template.'
    # Invalid content gets one repair on the explicitly configured provider.
    for prov in ai_provider_chain():
        key = env_key(prov.get('key_env', ''))
        if not key:
            continue
        for attempt in range(2):
            payload = {'model': prov['model'], 'messages': messages,
                       'response_format': {'type': 'json_object'}}
            try:
                req = urllib.request.Request(prov['url'])
                req.add_header('Authorization', f'Bearer {key}')
                req.add_header('Content-Type', 'application/json')
                with provider_urlopen(req, data=json.dumps(payload).encode(), timeout=timeout) as resp:
                    raw = json.loads(resp.read().decode())
                choice = raw['choices'][0]
                content = choice['message']['content'].strip()
            except Exception:
                last_err = 'AI provider unavailable. Retry later; your previous program is unchanged.'
                if attempt:
                    return None, last_err
                break
            try:
                if content.startswith('```'):
                    content = '\n'.join(content.splitlines()[1:-1])
                rx = json.loads(content)
                if isinstance(rx, dict) and rx.get('status') == 'needs_clarification':
                    questions = rx.get('questions')
                    if isinstance(questions, list) and questions and all(isinstance(q, dict) and q.get('field') == 'equipmentContext' and isinstance(q.get('question'), str) and 0 < len(q['question']) <= 500 for q in questions):
                        return {'status': 'needs_clarification', 'questions': questions[:3]}, None
                errors = validate_prescription(rx, clean)
                if choice.get('finish_reason') not in (None, 'stop'):
                    errors.append('provider response was incomplete or truncated')
            except (ValueError, TypeError, KeyError):
                errors = ['response must be complete valid JSON matching the prescription schema']
            if not errors:
                LAST_AI_SOURCE, LAST_AI_MODEL = prov.get('name', 'unknown'), prov['model']
                return finalize_prescription(rx, clean), None
            if attempt:
                return None, 'Prescription validation failed after one repair: ' + '; '.join(errors[:12]) + '. Previous program retained.'
            messages = messages + [
                {'role': 'assistant', 'content': content},
                {'role': 'user', 'content': 'Repair the complete JSON once. These deterministic validation errors must be fixed: ' + json.dumps(errors[:40])}]
    return None, last_err


def load_sessions():
    """Load sessions from SQLite into memory, pruning expired ones."""
    global SESSIONS
    try:
        SESSIONS = db.get_sessions()
    except Exception as e:
        print(f"[load_sessions error] {e}", file=sys.stderr)
        SESSIONS = {}


def save_sessions():
    """Persist the in-memory session table to SQLite."""
    try:
        db.save_sessions(SESSIONS)
    except Exception as e:
        print(f"[save_sessions error] {e}", file=sys.stderr)

# --------------- Password hashing helpers ---------------

def hash_password(password, salt=None):
    """Hash password with PBKDF2-HMAC-SHA256. Returns (hash_hex, salt_hex)."""
    if salt is None:
        salt = secrets.token_bytes(32)
    else:
        salt = bytes.fromhex(salt)
    dk = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, 200000)
    return dk.hex(), salt.hex()


def verify_password(password, stored_hash, stored_salt):
    """Verify password against stored hash and salt."""
    dk = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'),
                              bytes.fromhex(stored_salt), 200000)
    return secrets.compare_digest(dk.hex(), stored_hash)

# --------------- User persistence helpers ---------------

def read_users():
    """Read all users from SQLite as {username: {...}}."""
    try:
        return db.get_users()
    except Exception as e:
        print(f"[read_users error] {e}", file=sys.stderr)
    return {}


def write_users(users_data):
    """Replace the users table with the supplied mapping."""
    try:
        db.write_users(users_data)
    except Exception as e:
        print(f"[write_users error] {e}", file=sys.stderr)
        raise

# --------------- State persistence helpers (per-user) ---------------

def get_state_path(username):
    """Legacy path of the per-user JSON state file (import reference only)."""
    # Sanitize username for filesystem safety
    safe = "".join(c for c in username if c.isalnum() or c in ('_', '-'))
    return os.path.join(STATE_DIR, f"state_{safe}.json")


def read_state_file(username):
    """Read a user's state from SQLite, or None if missing/corrupt.

    The returned dict carries `_version` and `_updated_at` metadata so
    clients can resolve multi-device conflicts.
    """
    try:
        return db.get_state(username)
    except Exception as e:
        print(f"[read_state_file error] {e}", file=sys.stderr)
    return None


def write_state_file(username, data):
    """Persist a user's state to SQLite, bumping version and updated_at."""
    db.save_state(username, data)

# --------------- Session helpers ---------------

def create_session(username, remember=False):
    """Create a new session token for the user."""
    token = secrets.token_hex(32)
    ttl = SESSION_TTL_REMEMBER if remember else SESSION_TTL_DEFAULT
    SESSIONS[token] = {"username": username, "expires": time.time() + ttl}
    save_sessions()
    return token, ttl


def get_session_user(handler):
    """Extract username from session cookie, or None."""
    cookie_header = handler.headers.get("Cookie", "")
    if not cookie_header:
        return None
    cookies = http.cookies.SimpleCookie()
    try:
        cookies.load(cookie_header)
    except Exception:
        return None
    morsel = cookies.get("session_token")
    if not morsel:
        return None
    token = morsel.value
    entry = SESSIONS.get(token)
    if not entry or not isinstance(entry, dict):
        return None
    if entry.get("expires", 0) < time.time():
        del SESSIONS[token]
        save_sessions()
        return None
    return entry.get("username")


def secure_cookies_enabled():
    """FITNESS_SECURE_COOKIES=1 marks session cookies Secure (HTTPS proxy deployments)."""
    raw = os.environ.get("FITNESS_SECURE_COOKIES", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("", "0", "false", "no", "off"):
        return False
    raise ValueError("FITNESS_SECURE_COOKIES must be 1/0, true/false, yes/no or on/off")


def _cookie_attributes():
    return "; HttpOnly; Path=/; SameSite=Lax" + ("; Secure" if secure_cookies_enabled() else "")


def set_session_cookie(handler, token, max_age=30*86400):
    """Set the session cookie header."""
    cookie = f"session_token={token}; Max-Age={max_age}" + _cookie_attributes()
    handler.send_header("Set-Cookie", cookie)


def clear_session_cookie(handler):
    """Clear the session cookie."""
    cookie = "session_token=; Max-Age=0" + _cookie_attributes()
    handler.send_header("Set-Cookie", cookie)

# --------------- Invite code helpers ---------------

def read_invites():
    """Read invite codes from SQLite as {code: {...}}."""
    try:
        return db.get_invites()
    except Exception as e:
        print(f"[read_invites error] {e}", file=sys.stderr)
    return {}


def write_invites(invites_data):
    """Replace the invites table with the supplied mapping."""
    try:
        db.write_invites(invites_data)
    except Exception as e:
        print(f"[write_invites error] {e}", file=sys.stderr)
        raise


def generate_invite_code(coach_username):
    """Generate a unique 8-char alphanumeric invite code for a coach."""
    invites = read_invites()
    for _ in range(20):
        code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(8))
        if code not in invites:
            invites[code] = {
                "coach": coach_username,
                "created": time.time(),
                "used_by": None,
                "used_at": None,
                "expires": time.time() + INVITE_TTL,
                "max_uses": 1,
                "revoked": False
            }
            write_invites(invites)
            return code, invites[code]
    return None, None


def validate_invite_code(code):
    """Validate an invite code. Returns (coach_username, error_string)."""
    invites = read_invites()
    invite = invites.get(code)
    if not invite:
        return None, "Invalid invite code"
    if invite.get("revoked"):
        return None, "Invite code has been revoked"
    if invite.get("used_by"):
        return None, "Invite code has already been used"
    if invite.get("expires", 0) < time.time():
        return None, "Invite code has expired"
    return invite["coach"], None


def mark_invite_used(code, username):
    """Mark an invite code as used by a specific user."""
    invites = read_invites()
    if code in invites:
        invites[code]["used_by"] = username
        invites[code]["used_at"] = time.time()
        write_invites(invites)

# --------------- Coach auth helpers ---------------

def get_user_role(username):
    """Get the role of a user. Defaults to 'user' if not set."""
    users = read_users()
    user = users.get(username, {})
    return user.get("role", "user")


def get_coach_user(handler):
    """Extract coach username from session. Returns (username, user_data) or (None, None)."""
    username = get_session_user(handler)
    if not username:
        return None, None
    users = read_users()
    user_data = users.get(username, {})
    if user_data.get("role") != "coach":
        return None, None
    return username, user_data


def verify_client_ownership(coach_username, client_username):
    """Check if a client belongs to a specific coach."""
    users = read_users()
    client = users.get(client_username, {})
    return client.get("coach") == coach_username

class DashboardHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def finish(self):
        try:
            super().finish()
        finally:
            db.close_connection()

    STATIC_ASSETS = {
        '/': 'index.html', '/index.html': 'index.html',
        '/master': 'master.html', '/master/': 'master.html',
        '/master.html': 'master.html', '/apple-touch-icon.png': 'apple-touch-icon.png',
        '/manifest.webmanifest': 'manifest.webmanifest', '/sw.js': 'sw.js',
        '/icon-192.png': 'icon-192.png', '/icon-512.png': 'icon-512.png',
    }
    # Explicit types for assets the standard mimetypes table may not know.
    STATIC_TYPES = {
        'manifest.webmanifest': 'application/manifest+json',
        'sw.js': 'text/javascript; charset=utf-8',
    }

    def send_head(self):
        # Never delegate path resolution or directory listings to the base class.
        asset = self.STATIC_ASSETS.get(urllib.parse.urlsplit(self.path).path)
        if asset is None:
            self.send_error(404, "Not found")
            return None
        path = os.path.join(BASE_DIR, asset)
        if os.path.islink(path) or not os.path.isfile(path):
            self.send_error(404, "Not found")
            return None
        stream = open(path, 'rb')
        self.send_response(200)
        self.send_header('Content-Type', self.STATIC_TYPES.get(asset) or self.guess_type(path))
        self.send_header('Content-Length', str(os.fstat(stream.fileno()).st_size))
        self.end_headers()
        return stream

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        return self.rfile.read(length).decode("utf-8")

    def _json_response(self, code, data, set_cookie_token=None, cookie_max_age=None, clear_cookie=False):
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        if set_cookie_token:
            set_session_cookie(self, set_cookie_token, max_age=cookie_max_age or 30*86400)
        if clear_cookie:
            clear_session_cookie(self)
        self.end_headers()
        self.wfile.write(json.dumps(data).encode("utf-8"))

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path in self.STATIC_ASSETS:
            return super().do_GET()

        if parsed.path == "/api/config":
            self._json_response(200, {
                "ok": True,
                "open_registration": open_registration_enabled(),
                "coach_registration": bool(COACH_REGISTRATION_KEY),
            })
            return

        if parsed.path == "/api/me":
            username = get_session_user(self)
            if not username:
                self._json_response(200, {"ok": True, "user": None})
                return
            users = read_users()
            user_data = users.get(username, {})
            self._json_response(200, {
                "ok": True,
                "user": {
                    "username": username,
                    "display_name": user_data.get("display_name", username),
                    "role": user_data.get("role", "user")
                }
            })
            return

        if parsed.path == "/api/state":
            username = get_session_user(self)
            if not username:
                self._json_response(401, {"ok": False, "error": "Not authenticated"})
                return
            state_data = read_state_file(username)
            # Server-side weekly rollover: close out a stale week before the
            # client sees it, so every device gets the same fresh week.
            if isinstance(state_data, dict):
                state_data, rolled = db.check_and_apply_weekly_rollover(username, state_data)
                if rolled:
                    try:
                        write_state_file(username, state_data)
                        state_data = read_state_file(username)
                    except Exception as e:
                        print(f"[weekly rollover persist error] {e}", file=sys.stderr)
            self._json_response(200, {"ok": True, "state": state_data})
            return

        # --------------- Coach API GET routes ---------------

        if parsed.path == "/api/coach/clients":
            coach_name, coach_data = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            users = read_users()
            clients = []
            now_ts = time.time()
            for u, uinfo in users.items():
                if uinfo.get("coach") != coach_name:
                    continue
                s = read_state_file(u) or {}
                prog = s.get("program") or {}
                stats = s.get("stats") or {}
                clinical = prog.get("clinical") or {}
                onboarded = bool(s.get("onboarded") or "program" in s)
                daily = s.get("daily") or {}
                recent_days = sorted(list(daily.keys()), reverse=True)
                last_active = recent_days[0] if recent_days else stats.get("lastScan", "-")
                created_ts = uinfo.get("created", 0)
                try:
                    created_str = datetime.datetime.fromtimestamp(created_ts).strftime("%Y-%m-%d") if created_ts else "-"
                except Exception:
                    created_str = "-"
                # Compliance: count completed workouts this week
                checks = s.get("checks") or {}
                total_exercises = 0
                done_exercises = 0
                for wid, exs in checks.items():
                    if isinstance(exs, dict):
                        for eid, val in exs.items():
                            total_exercises += 1
                            if val:
                                done_exercises += 1
                    elif isinstance(exs, bool):
                        # Simple key: "workoutId_exerciseIdx" = true/false
                        total_exercises += 1
                        if exs:
                            done_exercises += 1
                compliance = round((done_exercises / total_exercises * 100) if total_exercises > 0 else 0)
                # Days since last active
                days_inactive = 999
                if last_active and last_active != "-":
                    try:
                        last_dt = datetime.datetime.strptime(last_active, "%Y-%m-%d")
                        days_inactive = (datetime.datetime.now() - last_dt).days
                    except Exception:
                        pass
                # New users (joined < 3 days) default to on_track, not inactive
                account_age_days = (now_ts - created_ts) / 86400 if created_ts else 999
                if account_age_days < 3 and days_inactive > 3:
                    status = "on_track"
                elif days_inactive <= 3:
                    status = "on_track"
                elif days_inactive <= 7:
                    status = "needs_attention"
                else:
                    status = "inactive"

                # 7-day activity strip (6 days ago to today)
                activity_7d = []
                today_dt = datetime.date.today()
                day_letters = ["M", "T", "W", "T", "F", "S", "S"]
                for d_offset in range(6, -1, -1):
                    day_d = today_dt - datetime.timedelta(days=d_offset)
                    day_str = day_d.strftime("%Y-%m-%d")
                    day_letter = day_letters[day_d.weekday()]
                    is_active = False
                    if day_str in daily:
                        d_entry = daily[day_str]
                        d_checks = d_entry.get("checks") or {}
                        if any(bool(v) for v in d_checks.values()):
                            is_active = True
                        elif d_entry.get("cardio", {}).get("treadmill", {}).get("done") or d_entry.get("cardio", {}).get("bike", {}).get("done"):
                            is_active = True
                    if day_str == last_active and not is_active:
                        is_active = True
                    activity_7d.append({
                        "date": day_str,
                        "day": day_letter,
                        "active": is_active,
                        "is_today": (d_offset == 0)
                    })

                clients.append({
                    "username": u,
                    "display_name": uinfo.get("display_name", u),
                    "created_str": created_str,
                    "onboarded": onboarded,
                    "program_title": prog.get("title") or prog.get("name") or ("Not Onboarded" if not onboarded else "Custom"),
                    "split_name": prog.get("splitName", "-"),
                    "current_week": s.get("current_week", 1),
                    "last_active": last_active,
                    "days_inactive": days_inactive,
                    "compliance": compliance,
                    "activity_7d": activity_7d,
                    "status": status,
                    "weight": stats.get("weight", "-"),
                    "bf": stats.get("bf", "-"),
                    "muscle_kg": stats.get("muscleKg", "-"),
                    "target_kcal": clinical.get("targetKcal", "-"),
                    "goal": clinical.get("goal", "-"),
                })
            clients.sort(key=lambda x: x["username"])
            self._json_response(200, {"ok": True, "clients": clients})
            return

        if parsed.path.startswith("/api/coach/client/") and not parsed.path.endswith(("/program", "/ai-prescribe", "/note")):
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            target = parsed.path.split("/api/coach/client/")[1].strip().strip("/").lower()
            if not target:
                self._json_response(400, {"ok": False, "error": "Client username required"})
                return
            if not verify_client_ownership(coach_name, target):
                self._json_response(403, {"ok": False, "error": "Client does not belong to you"})
                return
            s = read_state_file(target) or {}
            self._json_response(200, {"ok": True, "username": target, "state": s})
            return

        if parsed.path == "/api/coach/invites":
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            invites = read_invites()
            coach_invites = []
            now_ts = time.time()
            for code, inv in invites.items():
                if inv.get("coach") != coach_name:
                    continue
                if inv.get("revoked"):
                    inv_status = "revoked"
                elif inv.get("used_by"):
                    inv_status = "used"
                elif inv.get("expires", 0) < now_ts:
                    inv_status = "expired"
                else:
                    inv_status = "active"
                try:
                    created_str = datetime.datetime.fromtimestamp(inv["created"]).strftime("%Y-%m-%d %H:%M")
                except Exception:
                    created_str = "-"
                try:
                    expires_str = datetime.datetime.fromtimestamp(inv["expires"]).strftime("%Y-%m-%d %H:%M")
                except Exception:
                    expires_str = "-"
                coach_invites.append({
                    "code": code,
                    "status": inv_status,
                    "created": created_str,
                    "expires": expires_str,
                    "used_by": inv.get("used_by"),
                    "used_at": inv.get("used_at"),
                })
            coach_invites.sort(key=lambda x: x["created"], reverse=True)
            self._json_response(200, {"ok": True, "invites": coach_invites})
            return

        if parsed.path == "/api/coach/templates":
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            tpl_data = read_templates()
            coach_tpls = tpl_data.get(coach_name, [])
            all_tpls = list(SYSTEM_DEFAULT_TEMPLATES) + coach_tpls
            self._json_response(200, {"ok": True, "templates": all_tpls})
            return

        if parsed.path == "/api/admin/users":
            username = get_session_user(self)
            if not username or get_user_role(username) != "coach":
                self._json_response(403, {"ok": False, "error": "Unauthorized: admin only"})
                return

            users = read_users()
            athletes = []
            for u, uinfo in users.items():
                if u != username and uinfo.get("coach") != username:
                    continue
                s = read_state_file(u) or {}
                onboarded = bool(s.get("onboarded", False))
                prog = s.get("program") or {}
                clinical = prog.get("clinical") or {}
                stats = s.get("stats") or {}

                created_ts = uinfo.get("created", 0)
                try:
                    created_str = datetime.datetime.fromtimestamp(created_ts).strftime("%Y-%m-%d %H:%M") if created_ts else "-"
                except Exception:
                    created_str = "-"

                program_title = prog.get("name") or prog.get("title") or "Not Onboarded"
                split_name = prog.get("splitName") or "-"
                goal = clinical.get("goal") or "-"
                target_kcal = clinical.get("targetKcal") or "-"
                target_protein = clinical.get("targetProtein") or "-"

                # Athlete gender determination
                gender = s.get("protocolGender")
                if not gender and isinstance(prog, dict):
                    gender = (prog.get("intake") or {}).get("gender")
                if not gender:
                    gender = "unspecified"

                # Athlete location determination
                location = s.get("trainingLocation")
                if not location and isinstance(prog, dict):
                    location = (prog.get("intake") or {}).get("location") or (prog.get("intake") or {}).get("gym")
                if not location or location in ["commercial", "gym"]:
                    location = "gym"
                elif location == "home":
                    location = "home"
                else:
                    location = "gym"

                daily = s.get("daily") or {}
                recent_days = sorted(list(daily.keys()), reverse=True)
                last_active = recent_days[0] if recent_days else stats.get("lastScan", "-")

                athletes.append({
                    "username": u,
                    "display_name": uinfo.get("display_name", u),
                    "created_str": created_str,
                    "is_self": (u == username),
                    "gender": gender,
                    "location": location,
                    "onboarded": onboarded,
                    "program_title": program_title,
                    "split_name": split_name,
                    "goal": goal,
                    "weight": stats.get("weight", "-"),
                    "bf": stats.get("bf", "-"),
                    "muscle_kg": stats.get("muscleKg", "-"),
                    "target_kcal": target_kcal,
                    "target_protein": target_protein,
                    "last_active": last_active
                })

            athletes.sort(key=lambda x: (not x["is_self"], x["username"]))
            self._json_response(200, {"ok": True, "athletes": athletes})
            return

        if parsed.path.startswith("/api/admin/user/"):
            username = get_session_user(self)
            if not username or get_user_role(username) != "coach":
                self._json_response(403, {"ok": False, "error": "Unauthorized"})
                return
            target_user = parsed.path.split("/api/admin/user/")[1].strip().lower()
            users = read_users()
            if target_user not in users:
                self._json_response(404, {"ok": False, "error": "User not found"})
                return
            if target_user != username and not verify_client_ownership(username, target_user):
                self._json_response(403, {"ok": False, "error": "Client does not belong to you"})
                return
            s = read_state_file(target_user) or {}
            self._json_response(200, {"ok": True, "username": target_user, "state": s})
            return

        self.send_error(404, "Not found")

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/api/ai/prescribe":
            username = get_session_user(self)
            if not username:
                self._json_response(401, {"ok": False, "error": "Not authenticated"})
                return

            try:
                body = json.loads(self._read_body())
                intake = body.get("intake", {})
            except Exception as e:
                self._json_response(400, {"ok": False, "error": f"Invalid JSON payload: {e}"})
                return

            ai_data, err = request_ai_prescription(intake)
            if ai_data and ai_data.get("status") == "needs_clarification":
                self._json_response(200, {"ok": False, "status": "needs_clarification",
                                          "questions": ai_data["questions"],
                                          "error": "Equipment details required. Previous program retained."})
            elif ai_data and isinstance(ai_data, dict) and "workouts" in ai_data:
                self._json_response(200, {
                    "ok": True,
                    "source": LAST_AI_SOURCE,
                    "model": LAST_AI_MODEL,
                    "prescription": ai_data
                })
            else:
                self._json_response(400 if err and err.startswith("Invalid intake:") else 502, {
                    "ok": False,
                    "error": f"AI synthesis error: {err}",
                    "source": "failed"
                })
            return

        # --------------- Coach POST routes ---------------

        if parsed.path == "/api/coach/register":
            if not COACH_REGISTRATION_KEY:
                self._json_response(403, {"ok": False, "error": "Coach registration is disabled; configure an operator key"})
                return
            try:
                body = json.loads(self._read_body())
            except (ValueError, UnicodeError):
                self._json_response(400, {"ok": False, "error": "Invalid JSON"})
                return
            if not secrets.compare_digest(str(body.get("registration_key", "")), COACH_REGISTRATION_KEY):
                self._json_response(403, {"ok": False, "error": "Invalid registration key"})
                return
            username = str(body.get("username", "")).strip().lower()
            password = str(body.get("password", ""))
            if not 3 <= len(username) <= 20 or not all(c.isascii() and (c.isalnum() or c == '_') for c in username) or len(password) < 12:
                self._json_response(400, {"ok": False, "error": "Use a 3-20 character username and password of at least 12 characters"})
                return
            users = read_users()
            if username in users:
                self._json_response(409, {"ok": False, "error": "Username already taken"})
                return
            digest, salt = hash_password(password)
            display_name = str(body.get("display_name", "")).strip() or username
            users[username] = {"hash": digest, "salt": salt, "created": time.time(), "display_name": display_name, "role": "coach"}
            write_users(users)
            write_state_file(username, {"onboarded": False})
            token, ttl = create_session(username, bool(body.get("remember")))
            self._json_response(200, {"ok": True, "user": {"username": username, "display_name": display_name, "role": "coach"}}, set_cookie_token=token, cookie_max_age=ttl)
            return

        if parsed.path == "/api/coach/invite/generate":
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            code, invite_data = generate_invite_code(coach_name)
            if not code:
                self._json_response(500, {"ok": False, "error": "Failed to generate invite code"})
                return
            self._json_response(200, {
                "ok": True,
                "code": code,
                "expires": invite_data["expires"]
            })
            return

        if parsed.path == "/api/coach/templates":
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            try:
                body = json.loads(self._read_body())
            except Exception:
                self._json_response(400, {"ok": False, "error": "Invalid JSON"})
                return
            title = str(body.get("title", "")).strip()
            workouts = body.get("workouts", [])
            if not title or not workouts:
                self._json_response(400, {"ok": False, "error": "Template title and workouts required"})
                return
            tpl_id = body.get("id") or f"tpl_{int(time.time())}_{secrets.token_hex(3)}"
            tpl_obj = {
                "id": tpl_id,
                "title": title,
                "splitName": str(body.get("splitName", "")).strip(),
                "description": str(body.get("description", "")).strip(),
                "workouts": workouts,
                "created_by": coach_name,
                "created_at": time.time(),
                "is_system": False
            }
            tpl_data = read_templates()
            if coach_name not in tpl_data:
                tpl_data[coach_name] = []
            existing_idx = next((i for i, t in enumerate(tpl_data[coach_name]) if t.get("id") == tpl_id), None)
            if existing_idx is not None:
                tpl_data[coach_name][existing_idx] = tpl_obj
            else:
                tpl_data[coach_name].append(tpl_obj)
            write_templates(tpl_data)
            self._json_response(200, {"ok": True, "message": "Template saved", "template": tpl_obj})
            return

        if parsed.path.startswith("/api/coach/template/") and parsed.path.endswith("/delete"):
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            tpl_id = parsed.path.replace("/api/coach/template/", "").replace("/delete", "").strip()
            if any(st.get("id") == tpl_id for st in SYSTEM_DEFAULT_TEMPLATES):
                self._json_response(400, {"ok": False, "error": "System templates cannot be deleted"})
                return
            tpl_data = read_templates()
            if coach_name in tpl_data:
                orig_len = len(tpl_data[coach_name])
                tpl_data[coach_name] = [t for t in tpl_data[coach_name] if t.get("id") != tpl_id]
                if len(tpl_data[coach_name]) < orig_len:
                    write_templates(tpl_data)
                    self._json_response(200, {"ok": True, "message": "Template deleted"})
                    return
            self._json_response(404, {"ok": False, "error": "Template not found"})
            return

        if parsed.path.startswith("/api/coach/client/") and parsed.path.endswith("/program"):
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            target = parsed.path.replace("/api/coach/client/", "").replace("/program", "").strip().lower()
            if not verify_client_ownership(coach_name, target):
                self._json_response(403, {"ok": False, "error": "Client does not belong to you"})
                return
            try:
                body = json.loads(self._read_body())
                program = body.get("program", {})
            except Exception:
                self._json_response(400, {"ok": False, "error": "Invalid JSON"})
                return
            state = read_state_file(target) or {}
            state["program"] = program
            state["onboarded"] = True
            state.setdefault("current_week", 1)
            state.setdefault("checks", {})
            state.setdefault("loads", {})
            write_state_file(target, state)
            self._json_response(200, {"ok": True, "message": f"Program pushed to {target}"})
            return

        if parsed.path.startswith("/api/coach/client/") and parsed.path.endswith("/ai-prescribe"):
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            target = parsed.path.replace("/api/coach/client/", "").replace("/ai-prescribe", "").strip().lower()
            if not verify_client_ownership(coach_name, target):
                self._json_response(403, {"ok": False, "error": "Client does not belong to you"})
                return
            try:
                body = json.loads(self._read_body())
                intake = body.get("intake", {})
            except Exception:
                self._json_response(400, {"ok": False, "error": "Invalid JSON"})
                return
            ai_data, err = request_ai_prescription(intake)
            if ai_data and ai_data.get("status") == "needs_clarification":
                self._json_response(200, {"ok": False, "status": "needs_clarification",
                                          "questions": ai_data["questions"],
                                          "error": "Equipment details required. Previous program retained."})
            elif ai_data and isinstance(ai_data, dict) and "workouts" in ai_data:
                self._json_response(200, {
                    "ok": True,
                    "source": LAST_AI_SOURCE,
                    "model": LAST_AI_MODEL,
                    "prescription": ai_data
                })
            else:
                self._json_response(400 if err and err.startswith("Invalid intake:") else 502, {
                    "ok": False,
                    "error": f"AI synthesis error: {err}",
                    "source": "failed"
                })
            return

        if parsed.path.startswith("/api/coach/client/") and parsed.path.endswith("/note"):
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            target = parsed.path.replace("/api/coach/client/", "").replace("/note", "").strip().lower()
            if not verify_client_ownership(coach_name, target):
                self._json_response(403, {"ok": False, "error": "Client does not belong to you"})
                return
            try:
                body = json.loads(self._read_body())
                note_text = str(body.get("text", "")).strip()
            except Exception:
                self._json_response(400, {"ok": False, "error": "Invalid JSON"})
                return
            if not note_text:
                self._json_response(400, {"ok": False, "error": "Note text required"})
                return
            state = read_state_file(target) or {}
            if "coachNotes" not in state:
                state["coachNotes"] = []
            state["coachNotes"].append({
                "text": note_text,
                "by": coach_name,
                "at": time.time()
            })
            write_state_file(target, state)
            self._json_response(200, {"ok": True, "message": "Note added"})
            return

        if parsed.path.startswith("/api/coach/invite/") and not parsed.path.endswith("/generate"):
            # DELETE invite (revoke) - handled as POST for simplicity
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            code = parsed.path.replace("/api/coach/invite/", "").strip().upper()
            invites = read_invites()
            if code not in invites:
                self._json_response(404, {"ok": False, "error": "Invite code not found"})
                return
            if invites[code].get("coach") != coach_name:
                self._json_response(403, {"ok": False, "error": "Not your invite code"})
                return
            invites[code]["revoked"] = True
            write_invites(invites)
            self._json_response(200, {"ok": True, "message": f"Invite {code} revoked"})
            return

        if parsed.path.startswith("/api/admin/user/") and parsed.path.endswith("/delete"):
            admin_user = get_session_user(self)
            if not admin_user or get_user_role(admin_user) != "coach":
                self._json_response(403, {"ok": False, "error": "Unauthorized: admin only"})
                return

            prefix = "/api/admin/user/"
            suffix = "/delete"
            target_user = parsed.path[len(prefix):-len(suffix)].strip().lower()

            if not target_user:
                self._json_response(400, {"ok": False, "error": "Target username required"})
                return

            if target_user == admin_user or not verify_client_ownership(admin_user, target_user):
                self._json_response(400, {"ok": False, "error": "Cannot delete this account"})
                return

            users = read_users()
            if target_user not in users:
                self._json_response(404, {"ok": False, "error": f"Athlete '{target_user}' not found"})
                return

            # 1. Remove the user from SQLite
            del users[target_user]
            write_users(users)

            # 2. Invalidate active sessions (memory + database)
            tokens_to_delete = [tok for tok, sess in SESSIONS.items() if sess.get("username") == target_user]
            for tok in tokens_to_delete:
                del SESSIONS[tok]
            if tokens_to_delete:
                save_sessions()
            db.delete_sessions_for_user(target_user)

            # 3. Archive the user's state to data/archive/ and remove it from SQLite
            state_data = db.get_state(target_user)
            if state_data is not None:
                archive_dir = os.path.join(STATE_DIR, "archive")
                os.makedirs(archive_dir, exist_ok=True)
                timestamp = int(time.time())
                archive_path = os.path.join(archive_dir, f"state_{target_user}_{timestamp}.json.bak")
                try:
                    with open(archive_path, "w", encoding="utf-8") as f:
                        json.dump(state_data, f, ensure_ascii=False, indent=2)
                    db.delete_state(target_user)
                except Exception as e:
                    print(f"[delete user archive error] {e}", file=sys.stderr)

            self._json_response(200, {
                "ok": True,
                "message": f"Athlete @{target_user} successfully removed and archived",
                "username": target_user
            })
            return

        if parsed.path == "/api/register":
            try:
                body = json.loads(self._read_body())
            except Exception:
                self._json_response(400, {"ok": False, "error": "Invalid JSON"})
                return

            username = str(body.get("username", "")).strip().lower()
            password = str(body.get("password", ""))
            display_name = str(body.get("display_name", "")).strip()
            invite_code = str(body.get("invite_code", "")).strip().upper() if body.get("invite_code") else None

            if not username or not password:
                self._json_response(400, {"ok": False, "error": "Username and password required"})
                return
            if len(username) < 3 or len(username) > 20:
                self._json_response(400, {"ok": False, "error": "Username must be 3-20 characters"})
                return
            if not username.isalnum() and not all(c.isalnum() or c == '_' for c in username):
                self._json_response(400, {"ok": False, "error": "Username must be alphanumeric or underscore"})
                return
            if len(password) < 12:
                self._json_response(400, {"ok": False, "error": "Password must be at least 12 characters"})
                return

            # An invite links the client to a coach. Without one, registration
            # is allowed only when open (personal) registration is enabled.
            coach_username = None
            if invite_code:
                coach_username, inv_err = validate_invite_code(invite_code)
                if not coach_username:
                    self._json_response(400, {"ok": False, "error": inv_err})
                    return
            elif not open_registration_enabled():
                self._json_response(400, {"ok": False, "error": "Invite code required to register"})
                return

            users = read_users()
            if username in users:
                self._json_response(409, {"ok": False, "error": "Username already taken"})
                return

            pw_hash, pw_salt = hash_password(password)
            new_user = {
                "hash": pw_hash,
                "salt": pw_salt,
                "created": time.time(),
                "display_name": display_name or username.capitalize(),
                "role": "user"
            }
            # Link to coach if invite code was valid
            if coach_username:
                new_user["coach"] = coach_username
                new_user["invited_by_code"] = invite_code
            users[username] = new_user
            write_users(users)

            # Mark invite as used
            if invite_code and coach_username:
                mark_invite_used(invite_code, username)

            initial_state = body.get("initial_state")
            if isinstance(initial_state, dict):
                try:
                    write_state_file(username, initial_state)
                except Exception as e:
                    print(f"[register initial_state error] {e}", file=sys.stderr)
            else:
                try:
                    write_state_file(username, {"onboarded": False})
                except Exception as e:
                    print(f"[register default state error] {e}", file=sys.stderr)

            remember = bool(body.get("remember", False))
            token, ttl = create_session(username, remember=remember)
            self._json_response(200, {
                "ok": True,
                "user": {
                    "username": username,
                    "display_name": users[username]["display_name"],
                    "role": "user"
                }
            }, set_cookie_token=token, cookie_max_age=ttl)
            return

        if parsed.path == "/api/login":
            try:
                body = json.loads(self._read_body())
            except Exception:
                self._json_response(400, {"ok": False, "error": "Invalid JSON"})
                return

            username = str(body.get("username", "")).strip().lower()
            password = str(body.get("password", ""))

            if not username or not password:
                self._json_response(400, {"ok": False, "error": "Username and password required"})
                return

            users = read_users()
            user = users.get(username)
            if not user:
                self._json_response(401, {"ok": False, "error": "Invalid username or password"})
                return

            if not verify_password(password, user["hash"], user["salt"]):
                self._json_response(401, {"ok": False, "error": "Invalid username or password"})
                return

            remember = bool(body.get("remember", False))
            token, ttl = create_session(username, remember=remember)
            self._json_response(200, {
                "ok": True,
                "user": {
                    "username": username,
                    "display_name": user.get("display_name", username),
                    "role": user.get("role", "user")
                }
            }, set_cookie_token=token, cookie_max_age=ttl)
            return

        if parsed.path == "/api/logout":
            # Remove session from memory and disk
            cookie_header = self.headers.get("Cookie", "")
            if cookie_header:
                cookies = http.cookies.SimpleCookie()
                try:
                    cookies.load(cookie_header)
                    morsel = cookies.get("session_token")
                    if morsel and morsel.value in SESSIONS:
                        del SESSIONS[morsel.value]
                        save_sessions()
                except Exception:
                    pass
            self._json_response(200, {"ok": True}, clear_cookie=True)
            return

        if parsed.path == "/api/state":
            username = get_session_user(self)
            if not username:
                self._json_response(401, {"ok": False, "error": "Not authenticated"})
                return

            try:
                state_data = json.loads(self._read_body())
                if isinstance(state_data, dict) and "state" in state_data and isinstance(state_data["state"], dict) and len(state_data) == 1:
                    state_data = state_data["state"]
            except Exception as e:
                self._json_response(400, {"ok": False, "error": f"Invalid JSON payload: {e}"})
                return

            now = time.time()
            # Server-side weekly rollover + versioned persist.
            try:
                state_data, rolled_over = db.check_and_apply_weekly_rollover(username, state_data)
                version, updated_at = db.save_state(username, state_data)
            except Exception as e:
                self._json_response(500, {"ok": False, "error": f"Failed to persist state: {e}"})
                return

            self._json_response(200, {
                "ok": True,
                "timestamp": now,
                "rolled_over": rolled_over,
                "_version": version,
                "_updated_at": updated_at,
            })
            return

        self.send_response(404)
        self.end_headers()

    def do_DELETE(self):
        """Handle DELETE requests for invite revocation."""
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/coach/invite/"):
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            code = parsed.path.replace("/api/coach/invite/", "").strip().upper()
            invites = read_invites()
            if code not in invites:
                self._json_response(404, {"ok": False, "error": "Invite code not found"})
                return
            if invites[code].get("coach") != coach_name:
                self._json_response(403, {"ok": False, "error": "Not your invite code"})
                return
            invites[code]["revoked"] = True
            write_invites(invites)
            self._json_response(200, {"ok": True, "message": f"Invite {code} revoked"})
            return

        if parsed.path.startswith("/api/coach/template/"):
            coach_name, _ = get_coach_user(self)
            if not coach_name:
                self._json_response(403, {"ok": False, "error": "Coach access required"})
                return
            tpl_id = parsed.path.replace("/api/coach/template/", "").strip()
            if any(st.get("id") == tpl_id for st in SYSTEM_DEFAULT_TEMPLATES):
                self._json_response(400, {"ok": False, "error": "System templates cannot be deleted"})
                return
            tpl_data = read_templates()
            if coach_name in tpl_data:
                orig_len = len(tpl_data[coach_name])
                tpl_data[coach_name] = [t for t in tpl_data[coach_name] if t.get("id") != tpl_id]
                if len(tpl_data[coach_name]) < orig_len:
                    write_templates(tpl_data)
                    self._json_response(200, {"ok": True, "message": "Template deleted"})
                    return
            self._json_response(404, {"ok": False, "error": "Template not found"})
            return
        self.send_response(404)
        self.end_headers()

def run():
    # Validate explicit configuration before creating runtime data.
    ai_provider_chain()
    open_registration_enabled()
    secure_cookies_enabled()
    if not 1 <= int(os.environ.get("FITNESS_AI_TIMEOUT", "60")) <= 600:
        raise ValueError("FITNESS_AI_TIMEOUT must be between 1 and 600 seconds")
    db.set_db_path(DB_PATH)
    db.init_db(DB_PATH)
    load_sessions()
    server = ThreadingHTTPServer((BIND_ADDR, PORT), DashboardHandler)
    print(f"Fitness Dashboard listening on {server.server_address[0]}:{server.server_address[1]}", flush=True)
    host, port = server.server_address[0], server.server_address[1]
    print(f"Open {host}:{port}/ in a browser (athlete), or {host}:{port}/master (coach)", flush=True)
    print("Self-registration without invite: " + ("on" if open_registration_enabled() else "off"), flush=True)
    print("Secure session cookies (HTTPS only): " + ("on" if secure_cookies_enabled() else "off"), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

if __name__ == "__main__":
    run()
