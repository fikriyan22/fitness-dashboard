# Fitness Dashboard

Source-only public edition for [wortelbiru/fitness-dashboard](https://github.com/wortelbiru/fitness-dashboard). A Python standard-library server and two standalone HTML/JavaScript dashboards. No package manager, build step, CDN, or installation is required.

## Quickstart (personal use, 1 minute)

```sh
python3 server.py
```

Open `http://127.0.0.1:8090/`, choose **Create Account**, pick a username and a password of at least 12 characters, and leave **Invite Code** blank. Choose a plan (Pemula/Beginner, Normal, or HYROX), enter age, height, and weight, then tap **Buat plan sekarang** ("create my plan now"), or **Next** to fine-tune goal, schedule, equipment, and health screening. Tap **Mulai latihan** ("start workout") to be guided set by set, or **Cara** ("how to") on any exercise for an animated demo. You can also tick exercises and type loads directly in the weekly program. Everything is saved to the server automatically.

Personal sign-up without an invite is enabled by default only while the server binds to a loopback address. Set `FITNESS_OPEN_REGISTRATION=0` to require coach invites, or `1` to allow it on other bind addresses.

## Quickstart (coach and clients)

Requires Python 3.10+ and a modern browser. Run from the repository directory:

```sh
python3 --version
export FITNESS_HOST=127.0.0.1
export FITNESS_PORT=8090
export FITNESS_COACH_REGISTRATION_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
python3 server.py
```

Open `http://127.0.0.1:8090/master`. Select **Register**, choose a new coach username and a password of at least 12 characters, and enter the operator key set above. Retrieve that key privately from your process environment; do not share or commit it. The server creates no accounts or known passwords on startup. Leaving the key unset disables coach registration. Anyone holding this key can create a coach, so remove it from the server environment and restart your own instance after registration if you want to close registration.

From the coach panel, generate an invite code. Clients register at `http://127.0.0.1:8090/` with their own username, password, and invite; the invite links the client to that coach. Invites expire after seven days, are single-use, and can be revoked. Coaches can use **My Dashboard** to access their own tracker. Clients can enter their own measurements and choose **Use starter plan (no AI)** during onboarding, or coaches can assign a template. AI is optional.

Stop this instance with Ctrl-C. Restart with the same data directory to retain accounts, sessions, programs, and tracking. This distribution does not automatically discover or import old JSON records.

## Features

- Three ready-made plans, switchable at any time from the dashboard: **Pemula** (Beginner, 3-day full body), **Normal** (4-day upper/lower), and **HYROX** (running intervals plus the eight race stations). Gym and home variants are included.
- Animated movement demos: every exercise has a **Cara** ("how to") button that opens a looping figure animation (pause and half-speed controls), step-by-step instructions, target muscles, a coach cue, and common mistakes. Animations are drawn in inline SVG; no images, video, or network access is needed.
- A **Today** card shows the scheduled session (or the next one on rest days) with a one-tap **Mulai latihan** ("start workout") button.
- Guided workout mode: one exercise at a time with set counter, weight entry saved to the tracker, an automatic rest timer (beep and vibration where supported), and a summary at the end.
- Mobile layout with bottom navigation.
- Installable web app (PWA): web app manifest, app icons, and a service worker that caches only the app shell (never `/api/` data). Chrome on Android shows an in-app **Pasang** ("install") banner when installation is available.
- The plan, demo, Today card, and guided-mode copy is in Indonesian; exercise names stay in common gym English.

- Multiple accounts, salted PBKDF2 password hashes, cookie sessions, login/logout, and persisted sessions.
- Coach/client ownership, invite generation/revocation, client summaries, coaching notes, reusable templates, and program assignment.
- SQLite state tracking with version timestamps and weekly rollover/history; browser local storage supports synchronization and UI preferences.
- Gym/home starter plans, exercise rotations, completion and load tracking, warmups, nutrition planning, water, and optional supplement checklists.
- Optional OpenAI-compatible prescription generation with intake filtering, equipment checks, structured validation, and at most one repair of invalid output. Failed AI generation preserves the previous program.

Starter exercises and meal examples are generic templates. Measurements, scan dates, personal notes, working weights, goals, and history are not prepopulated from any person. Calculated nutrition and goal estimates are planning aids, not measured health data or medical advice. Confirm equipment, exercise choices, loads, and any restrictions yourself; seek qualified advice for health concerns.

## Install on an Android phone

Chrome only offers a real install (own icon, full screen, no address bar) on a secure origin: HTTPS, or `localhost` on the same device.

1. Run the server on a computer and make your account first on `http://127.0.0.1:8090/`.
2. Restart it reachable from your Wi-Fi: `FITNESS_HOST=0.0.0.0 python3 server.py`, and find the computer's local IP address.
3. On the phone (same Wi-Fi), open Chrome and go to `chrome://flags/#unsafely-treat-insecure-origin-as-secure`. Enable it, enter `http://<computer-ip>:8090`, and relaunch Chrome. This is a developer setting for testing on a trusted home network only.
4. Open `http://<computer-ip>:8090/`, log in, and tap **Pasang** on the banner (or Chrome menu ⋮ → **Install app**).

Without step 3, Chrome's menu still offers **Add to Home screen**, which creates a shortcut that opens in the browser. For use outside your Wi-Fi, the server needs HTTPS on a public host: follow [DEPLOY.md](DEPLOY.md) and read the deployment limitations below. Offline, the installed app opens its cached shell, but signing in and syncing need the server.

## Configuration

The server reads **process environment variables only**. `.env.example` documents blank placeholders; `.env` files are not loaded. Export values in your shell or supply them through your own service manager. Empty `FITNESS_DATA_DIR` uses the default.

| Variable | Default | Meaning |
| --- | --- | --- |
| `FITNESS_HOST` | `127.0.0.1` | Bind address; keep localhost for local use. |
| `FITNESS_PORT` | `8090` | TCP port; `0` selects an unused port for tests. |
| `FITNESS_DATA_DIR` | `data` beside `server.py` | Private writable SQLite/archive directory; relative paths resolve from the working directory. |
| `FITNESS_COACH_REGISTRATION_KEY` | unset | Operator-supplied coach signup key; signup disabled when unset. |
| `FITNESS_OPEN_REGISTRATION` | on for loopback host, else off | `1` lets clients sign up without a coach invite; `0` requires an invite. Set `0` explicitly behind a reverse proxy, where the app binds to loopback. |
| `FITNESS_SECURE_COOKIES` | `0` | `1` marks session cookies `Secure` so browsers send them only over HTTPS; use it behind an HTTPS reverse proxy. |
| `FITNESS_AI_URL` | unset | Full HTTP(S) chat completion endpoint, e.g. `https://provider.example/v1/chat/completions`. |
| `FITNESS_AI_MODEL` | unset | Provider model identifier. |
| `FITNESS_AI_API_KEY` | unset | Provider bearer credential. |
| `FITNESS_AI_TIMEOUT` | `60` | Request timeout in seconds, integer 1–600. |

AI is disabled unless URL, model, and key are all explicitly supplied. Partial/invalid configuration fails at startup. There is one configured provider and no private fallback, file-based credential lookup, or host configuration discovery. Use HTTPS for a remote provider; HTTP is supported for a provider you operate locally. Redirects are rejected to keep credentials on the configured endpoint.

## Privacy and AI data flow

Accounts, salted password hashes, session tokens, invites, templates, user state, and weekly summaries are stored in `FITNESS_DATA_DIR/fitness.db` (including SQLite journal files). The browser keeps per-account dashboard state in local storage on the same origin. Coaches can read and modify their own clients' state and view their own tracker. Other coaches cannot access those clients through the API. Account deletion archives the client's state in the private data directory; it is **not** a comprehensive erasure function, and history/backups/browser copies may remain.

Ordinary tracking does not contact an AI service. Choosing AI generation sends the explicitly assembled intake to the configured endpoint: supplied age/sex/height/weight/body fat, goals, schedule, activity/diet/preferences, equipment inventory, reported medical/joint flags, notes/aspirations, and any confirmed exercise-specific load context. Unknown top-level fields, account identity, raw daily tracking, and arbitrary history are excluded by the prescription filter. User-written free text can still contain identifying information. A repair request also sends the first provider response and validation errors. The service receives the provider API key as an authorization header. Review the provider's retention/privacy policy and the intake before using AI. Provider output is validated but cannot guarantee exercise safety or clinical accuracy.

No cloud telemetry, email delivery, or analytics is configured. Local server access/error logs and browser storage can still reveal account activity. Keep the data directory, backups, logs, operator key, and provider credentials private. Avoid shared browser profiles and clear site storage when appropriate.

## Verification (no installs, no real AI requests)

All runtime fixtures use Python temporary directories, honoring `TMPDIR`; HTTP smoke binds only unused localhost ports. The subprocess smoke starts and stops only servers it creates. Tests never read another dashboard or runtime directory. AI tests use mocked responses or the disabled-provider path.

```sh
export TMPDIR="$(mktemp -d)"
python3 -m py_compile server.py db.py prescription.py && python3 -m unittest discover -s scripts
python3 scripts/test_sqlite_migration.py
node scripts/test_global_prescription.js
python3 scripts/verify_public.py --require-node
```

Node is used only if already installed: the VM regression suite exercises actual inline dashboard JavaScript with mock DOM/storage/fetch. The publication validator syntax-checks inline scripts in **both** HTML pages with `node --check`. Without Node, omit `--require-node` for a scan that clearly reports skipped JS syntax validation. No packages are installed. The unittest suite includes synthetic JSON migration, rollover, AI validation/repair, source scan negative fixtures, and independent real HTTP signup/login/state/restart/access-control smoke.

## Source-only publication review

Publish only the explicit manifest in `scripts/verify_public.py`: the three Python modules, two HTML pages, touch icon, README, mirrored instruction docs, `.gitignore`, `.env.example`, and the seven listed scripts. Never publish `data`, databases/journals, account/session files, logs, backups, exports, `output`, real environment files, or caches. `.gitignore` is defense in depth; it does not remove previously tracked files.

`python3 scripts/verify_public.py --require-node` reads only these candidates, rejects suspicious host paths, credential patterns, endpoints, literal account privileges, bootstrap passwords, populated measurement defaults, and icon metadata. It withholds matched values. On a clean source-only export, run:

```sh
python3 scripts/verify_public.py --root /path/to/source-export --strict-tree --require-node
```

`--strict-tree` also rejects unlisted files/directories (except `.git` metadata); run it before creating interpreter caches in the export. The normal scan intentionally does not approve or inspect runtime/output files. This is a heuristic privacy gate: manually review arbitrary prose, assets, the exact staged file list, and any future changes before publication. No license is supplied here; establish licensing/provenance before choosing one.

## Deployment limitations

This is a local/self-hosted prototype, **not production-ready**. Python's development HTTP server provides no TLS, request throttling, comprehensive input/body limits, or hardened public signup controls. Cookies are HttpOnly/SameSite=Lax; they are marked Secure only with `FITNESS_SECURE_COOKIES=1` behind an HTTPS proxy. Session/state synchronization and multi-request read-modify-write operations are not designed for multiple workers or hostile concurrent traffic. Server and browser timezone differences can affect weekly rollover.

Only `/`, `/index.html`, `/master`, `/master/`, `/master.html`, `/apple-touch-icon.png`, `/icon-192.png`, `/icon-512.png`, `/manifest.webmanifest`, and `/sw.js` are served as static assets. All other static paths (including Python source, configuration, dotfiles, runtime databases, and directory listings) return 404 for GET and HEAD. Authentication and ownership checks protect the state APIs. This allowlist does not make the server production-hardened.

Keep the default loopback binding. If you bind to any other address, leave `FITNESS_OPEN_REGISTRATION` unset or `0` so strangers cannot create accounts. Public exposure requires an independent security review, TLS/reverse proxy configuration, secure cookies, rate/body limits, CSRF/origin policy review, reliable backups and erasure policy, and concurrency design. Do not mount the repository/data directory as an unrestricted static web root. [DEPLOY.md](DEPLOY.md) describes a small trusted-group setup on a VPS (Caddy HTTPS, secure cookies, body limit, sandboxed systemd service, daily backups) and what it still leaves open, notably login throttling. This repository does not deploy or configure any service itself.
