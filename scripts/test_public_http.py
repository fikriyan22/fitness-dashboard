"""Independent subprocess smoke: synthetic accounts, TMPDIR, localhost only."""
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import secrets
import selectors
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server


class PublicHTTPTests(unittest.TestCase):
    def start_server(self, data, key, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith('FITNESS_')}
        env.update(FITNESS_DATA_DIR=str(data), FITNESS_HOST='127.0.0.1', FITNESS_PORT='0',
                   FITNESS_COACH_REGISTRATION_KEY=key, PYTHONDONTWRITEBYTECODE='1', **extra)
        self.process = subprocess.Popen([sys.executable, str(ROOT / 'server.py')],
                                        cwd=data, env=env, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True)
        ready = selectors.DefaultSelector()
        ready.register(self.process.stdout, selectors.EVENT_READ)
        try:
            self.assertTrue(ready.select(10), 'Server did not start within 10 seconds')
            line = self.process.stdout.readline().strip()
            self.assertTrue(line.startswith('Fitness Dashboard listening on 127.0.0.1:'))
            self.port = int(line.rsplit(':', 1)[1])
        finally:
            ready.close()

    def stop_server(self):
        if getattr(self, 'process', None):
            self.process.terminate()  # Only the subprocess created by this test.
            self.process.wait(timeout=10)
            self.process.stdout.close()
            self.process = None

    def request(self, method, path, body=None, cookie=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        headers = {'Content-Type': 'application/json'}
        if cookie:
            headers['Cookie'] = cookie
        try:
            conn.request(method, path, json.dumps(body) if body is not None else None, headers)
            response = conn.getresponse()
            payload = response.read()
            result = json.loads(payload) if response.getheader('Content-Type', '').startswith('application/json') else payload
            return response.status, result, response.getheader('Set-Cookie', '').split(';')[0]
        finally:
            conn.close()

    def assertPwaAssets(self):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            for path, ctype in (('/manifest.webmanifest', 'application/manifest+json'), ('/sw.js', 'text/javascript'),
                                ('/icon-192.png', 'image/png'), ('/icon-512.png', 'image/png')):
                conn.request('GET', path)
                response = conn.getresponse()
                payload = response.read()
                self.assertTrue(response.getheader('Content-Type', '').startswith(ctype), path)
                if path == '/manifest.webmanifest':
                    manifest = json.loads(payload)
                    self.assertEqual(manifest['start_url'], '/')
                    self.assertEqual(manifest['display'], 'standalone')
                    self.assertEqual({i['sizes'] for i in manifest['icons']}, {'192x192', '512x512'})
        finally:
            conn.close()

    def register_coach(self, name, key):
        status, body, cookie = self.request('POST', '/api/coach/register', {
            'username': name, 'password': self.password, 'registration_key': key,
            'display_name': 'Synthetic Coach'})
        self.assertEqual(status, 200)
        self.assertEqual(body['user']['role'], 'coach')
        return cookie

    def test_personal_registration_without_invite(self):
        with tempfile.TemporaryDirectory(prefix='public-http-', dir=os.environ.get('TMPDIR')) as tmp:
            data = Path(tmp)
            self.password = secrets.token_urlsafe(24)
            try:
                # Loopback default: personal sign-up is open and needs no coach.
                self.start_server(data, '')
                self.assertTrue(self.request('GET', '/api/config')[1]['open_registration'])
                status, body, solo = self.request('POST', '/api/register', {
                    'username': 'synthetic_solo', 'password': self.password})
                self.assertEqual(status, 200)
                self.assertEqual(body['user']['role'], 'user')
                state = self.request('GET', '/api/state', cookie=solo)[1]['state']
                state['loads'] = {'synthetic_0': '7.5'}
                self.assertEqual(self.request('POST', '/api/state', state, solo)[0], 200)
                self.assertEqual(self.request('GET', '/api/state', cookie=solo)[1]['state']['loads'],
                                 {'synthetic_0': '7.5'})
                # An invalid invite is still rejected rather than ignored.
                self.assertEqual(self.request('POST', '/api/register', {
                    'username': 'synthetic_bad', 'password': self.password, 'invite_code': 'NOPE99'})[0], 400)
                self.stop_server()
                # Explicitly closed: invite required again.
                self.start_server(data, '', FITNESS_OPEN_REGISTRATION='0')
                self.assertFalse(self.request('GET', '/api/config')[1]['open_registration'])
                status, body, _ = self.request('POST', '/api/register', {
                    'username': 'synthetic_closed', 'password': self.password})
                self.assertEqual(status, 400)
                self.assertIn('Invite code required', body['error'])
            finally:
                self.stop_server()

    def test_secure_cookie_flag_for_https_proxy(self):
        with tempfile.TemporaryDirectory(prefix='public-http-', dir=os.environ.get('TMPDIR')) as tmp:
            data = Path(tmp)
            self.password = secrets.token_urlsafe(24)
            try:
                self.start_server(data, '', FITNESS_OPEN_REGISTRATION='1')
                conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
                conn.request('POST', '/api/register', json.dumps({'username': 'synthetic_plain', 'password': self.password}),
                             {'Content-Type': 'application/json'})
                response = conn.getresponse(); response.read(); conn.close()
                self.assertNotIn('Secure', response.getheader('Set-Cookie', ''))
                self.stop_server()
                self.start_server(data, '', FITNESS_OPEN_REGISTRATION='1', FITNESS_SECURE_COOKIES='1')
                for path, body in (('/api/register', {'username': 'synthetic_tls', 'password': self.password}),
                                   ('/api/logout', {})):
                    conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
                    conn.request('POST', path, json.dumps(body), {'Content-Type': 'application/json'})
                    response = conn.getresponse(); response.read(); conn.close()
                    self.assertEqual(response.status, 200, path)
                    cookie = response.getheader('Set-Cookie', '')
                    self.assertIn('HttpOnly', cookie, path)
                    self.assertIn('; Secure', cookie, path)
            finally:
                self.stop_server()

    def test_clean_first_use_restart_and_access_boundaries(self):
        with tempfile.TemporaryDirectory(prefix='public-http-', dir=os.environ.get('TMPDIR')) as tmp:
            data = Path(tmp)
            self.password = secrets.token_urlsafe(24)
            key = secrets.token_urlsafe(24)
            try:
                self.start_server(data, '')
                self.assertEqual(self.request('GET', '/api/me')[1]['user'], None)
                self.assertEqual(self.request('POST', '/api/coach/register', {})[0], 403)
                # No bootstrap users and no implicit legacy imports on a clean run.
                import sqlite3
                with closing(sqlite3.connect(data / 'fitness.db')) as conn:
                    self.assertEqual(conn.execute('SELECT COUNT(*) FROM users').fetchone()[0], 0)
                self.stop_server()
                self.start_server(data, key)
                for path in ('/', '/index.html', '/master', '/master/', '/master.html', '/apple-touch-icon.png',
                             '/manifest.webmanifest', '/sw.js', '/icon-192.png', '/icon-512.png'):
                    self.assertEqual(self.request('GET', path)[0], 200, path)
                    self.assertEqual(self.request('HEAD', path)[0], 200, path)
                self.assertPwaAssets()
                for path in ('/server.py', '/db.py', '/prescription.py', '/README.md', '/AGENTS.md',
                             '/CLAUDE.md', '/.env', '/.env.example', '/.git/config', '/scripts/',
                             '/output/task.json', '/data/', '/data/fitness.db', '/fitness.db',
                             '/data/users.json', '/data/fitness.db-wal', '/backups/a.bak',
                             '/../server.py', '/%2e%2e/server.py', '/%73erver.py', '//server.py',
                             '/index.html/../server.py', '/index.html%00', '/index.html/anything'):
                    for method in ('GET', 'HEAD'):
                        self.assertEqual(self.request(method, path)[0], 404, (method, path))
                self.assertEqual(self.request('GET', '/api/state')[0], 401)
                self.assertEqual(self.request('POST', '/api/state', {})[0], 401)
                self.assertEqual(self.request('POST', '/api/coach/register', {'registration_key': 'incorrect'})[0], 403)
                coach = self.register_coach('synthetic_coach', key)
                other = self.register_coach('synthetic_other', key)
                status, invite, _ = self.request('POST', '/api/coach/invite/generate', {}, coach)
                self.assertEqual(status, 200)
                status, body, client = self.request('POST', '/api/register', {
                    'username': 'synthetic_client', 'password': self.password, 'invite_code': invite['code']})
                self.assertEqual(status, 200)
                self.assertEqual(body['user']['role'], 'user')
                self.assertEqual(self.request('POST', '/api/register', {
                    'username': 'synthetic_reuse', 'password': self.password, 'invite_code': invite['code']})[0], 400)
                self.assertEqual(self.request('POST', '/api/coach/invite/generate', {}, client)[0], 403)
                self.assertEqual(self.request('GET', '/api/admin/users', cookie=client)[0], 403)
                self.assertEqual(self.request('GET', '/api/coach/client/synthetic_client', cookie=other)[0], 403)
                self.assertEqual(self.request('GET', '/api/admin/user/synthetic_client', cookie=other)[0], 403)
                self.assertEqual(self.request('POST', '/api/admin/user/synthetic_client/delete', {}, other)[0], 400)
                directory = self.request('GET', '/api/admin/users', cookie=other)[1]['athletes']
                self.assertEqual([u['username'] for u in directory], ['synthetic_other'])
                templates = self.request('GET', '/api/coach/templates', cookie=coach)[1]['templates']
                self.assertTrue(templates)
                program = templates[0]
                self.assertEqual(self.request('POST', '/api/coach/templates', program, coach)[0], 200)
                self.assertEqual(self.request('POST', '/api/coach/client/synthetic_client/program', {'program': program}, coach)[0], 200)
                state = self.request('GET', '/api/state', cookie=client)[1]['state']
                self.assertEqual(state['program']['title'], program['title'])
                state['loads'] = {'synthetic_0': '5'}
                self.assertEqual(self.request('POST', '/api/state', state, client)[0], 200)
                self.assertEqual(self.request('POST', '/api/coach/client/synthetic_client/note', {'text': 'Synthetic coaching note'}, coach)[0], 200)
                # Complete bodyweight intake exercises the disabled-provider path, no request leaves localhost.
                status, body, _ = self.request('POST', '/api/ai/prescribe', {'intake': {
                    'frequency': 3, 'location': 'home', 'equipmentDetail': 'home_bodyweight'}}, client)
                self.assertEqual(status, 502)
                self.assertIn('disabled', body['error'])
                # Revocations survive SQLite round trips.
                code = self.request('POST', '/api/coach/invite/generate', {}, coach)[1]['code']
                self.assertEqual(self.request('DELETE', '/api/coach/invite/' + code, cookie=coach)[0], 200)
                self.assertEqual(self.request('POST', '/api/register', {
                    'username': 'synthetic_revoked', 'password': self.password, 'invite_code': code})[0], 400)
                self.stop_server()
                self.start_server(data, key)
                self.assertEqual(self.request('GET', '/api/me', cookie=client)[1]['user']['username'], 'synthetic_client')
                restored = self.request('GET', '/api/state', cookie=client)[1]['state']
                self.assertEqual(restored['loads'], {'synthetic_0': '5'})
                self.assertEqual(restored['coachNotes'][0]['text'], 'Synthetic coaching note')
                self.assertGreaterEqual(restored['_version'], 2)
                self.assertNotIn('loads', self.request('GET', '/api/state', cookie=other)[1]['state'])
                self.assertEqual(self.request('POST', '/api/logout', {}, client)[0], 200)
                self.assertEqual(self.request('GET', '/api/state', cookie=client)[0], 401)
                self.assertEqual(self.request('POST', '/api/login', {'username': 'synthetic_client', 'password': 'incorrect'})[0], 401)
                status, _, logged_in = self.request('POST', '/api/login', {'username': 'synthetic_client', 'password': self.password})
                self.assertEqual(status, 200)
                self.assertEqual(self.request('GET', '/api/state', cookie=logged_in)[1]['state']['loads'], restored['loads'])
            finally:
                self.stop_server()

    def test_static_allowlist_rejects_symlink(self):
        import threading
        with tempfile.TemporaryDirectory(prefix='public-static-', dir=os.environ.get('TMPDIR')) as tmp:
            root = Path(tmp)
            (root / 'private.txt').write_text('Synthetic private marker', encoding='utf-8')
            (root / 'index.html').symlink_to(root / 'private.txt')
            class QuietHandler(server.DashboardHandler):
                def log_message(self, *args):
                    pass
            with patch.object(server, 'BASE_DIR', str(root)):
                httpd = server.ThreadingHTTPServer(('127.0.0.1', 0), QuietHandler)
                thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                thread.start()
                self.port = httpd.server_address[1]
                try:
                    self.assertEqual(self.request('GET', '/')[0], 404)
                    self.assertEqual(self.request('HEAD', '/')[0], 404)
                finally:
                    httpd.shutdown()
                    httpd.server_close()
                    thread.join()

    def test_explicit_ai_configuration_only(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(server.urllib.request, 'urlopen', side_effect=AssertionError('No real AI requests')):
            self.assertEqual(server.ai_provider_chain(), [])
            result, error = server.request_ai_prescription({'frequency': 3, 'location': 'home', 'equipmentDetail': 'home_bodyweight'})
            self.assertIsNone(result)
            self.assertIn('disabled', error)
            os.environ['FITNESS_AI_MODEL'] = 'example-model'
            with self.assertRaises(ValueError):
                server.ai_provider_chain()
            os.environ.update(FITNESS_AI_URL='https://provider.example/v1/chat/completions', FITNESS_AI_API_KEY='placeholder')
            self.assertEqual(len(server.ai_provider_chain()), 1)
            with self.assertRaises(ValueError):
                server.NoProviderRedirect().redirect_request(None, None, 302, '', {}, 'https://other.example/')
            os.environ['FITNESS_AI_URL'] = 'file:///example'
            with self.assertRaises(ValueError):
                server.ai_provider_chain()


if __name__ == '__main__':
    unittest.main()
