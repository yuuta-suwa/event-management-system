"""Vercel entrypoint for the isolated Ver.3.5 UI demo.

Runs the unchanged Ver.3.4/3.5 FastAPI app (server/main.py) with fictional data only.
Safety settings are forced here, not taken from the hosting environment:
- DEMO_MODE=1 and LINE_MODE=dry_run; LINE tokens and live-send switches are removed.
- The SQLite DB and uploaded evidence live under /tmp, so every new server instance starts
  again from the synthetic design scenario (scripts/seed_ui_design_scenario.py).
No real people, payroll amounts, bank links, LINE/Push delivery or Supabase are used.
"""
import datetime
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TMP = Path(os.environ.get('LEI_DEMO_TMP', '/tmp/lei-style-demo'))
SEED_DIR = ROOT / 'build_seed'

os.environ['DEMO_MODE'] = '1'
os.environ['LINE_MODE'] = 'dry_run'
for key in ('LINE_ENABLE_LIVE_SEND', 'LINE_CHANNEL_ACCESS_TOKEN', 'LINE_CHANNEL_SECRET'):
    os.environ.pop(key, None)
os.environ['PAYMENT_DB_PATH'] = str(TMP / 'demo.sqlite3')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def current_period():
    jst = datetime.timezone(datetime.timedelta(hours=9))
    return datetime.datetime.now(jst).strftime('%Y-%m')


def prepare_database():
    db = Path(os.environ['PAYMENT_DB_PATH'])
    if db.exists():
        return
    db.parent.mkdir(parents=True, exist_ok=True)
    seeded = SEED_DIR / f'design-{current_period()}.sqlite3'
    if seeded.exists():
        shutil.copyfile(seeded, db)
        return
    from scripts.seed_ui_design_scenario import seed
    seed(current_period())


prepare_database()

import server.main as _server  # noqa: E402

# The bundled filesystem is read-only on Vercel: keep demo evidence uploads in /tmp.
_server.STORAGE = TMP / 'evidences'
_server.STORAGE.mkdir(parents=True, exist_ok=True)

# --- Demo-only interim fix (QA 2026-12-12, defect D-01) -------------------------------
# Vercel runs several instances, each with its own /tmp SQLite. Every instance starts from
# the same build-time seed, so reads match, but a login row exists only on the instance that
# handled /api/login, and parallel API calls from the page land elsewhere and get 401.
# This wrapper adds an HMAC-signed cookie (le_portable) that lets any instance re-create the
# same session row. It does not touch server/ code, sessions stay 8h, and the signing key
# is generated per build (build_seed/session_key) or taken from LEI_DEMO_SESSION_KEY. Writes are still per instance: the production fix is the
# shared PostgreSQL database in docs/ver35/PRODUCTION_DESIGN_Ver3.5.md.
import base64  # noqa: E402
import hashlib  # noqa: E402
import hmac  # noqa: E402
import json  # noqa: E402
import secrets  # noqa: E402
from http.cookies import SimpleCookie  # noqa: E402

from server.db import connect as _connect, now as _now  # noqa: E402

PORTABLE = 'le_portable'
_KEY_FILE = SEED_DIR / 'session_key'  # random per build, written by scripts/vercel_build_seed.py
try:
    _FILE_KEY = _KEY_FILE.read_text().strip()
except OSError:
    _FILE_KEY = ''
_KEY = (os.environ.get('LEI_DEMO_SESSION_KEY') or _FILE_KEY or secrets.token_hex(32)).encode()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def sign_session(token_hash, user_id, csrf, expires):
    body = _b64(json.dumps([token_hash, user_id, csrf, expires], separators=(',', ':')).encode())
    return body + '.' + hmac.new(_KEY, body.encode(), hashlib.sha256).hexdigest()


def restore_session(token, portable):
    """Re-create the signed session row on this instance; True if it is usable."""
    try:
        body, sig = portable.rsplit('.', 1)
        if not hmac.compare_digest(sig, hmac.new(_KEY, body.encode(), hashlib.sha256).hexdigest()):
            return False
        token_hash, user_id, csrf, expires = json.loads(_unb64(body))
    except (ValueError, TypeError):
        return False
    if not hmac.compare_digest(token_hash, hashlib.sha256(token.encode()).hexdigest()) or expires < _now():
        return False
    with _connect() as db:
        db.execute('INSERT OR IGNORE INTO sessions VALUES(?,?,?,?)', (token_hash, user_id, csrf, expires))
    return True


def _cookies(scope):
    jar = SimpleCookie()
    for name, value in scope.get('headers', []):
        if name == b'cookie':
            try:
                jar.load(value.decode('latin-1'))
            except Exception:
                pass
    return {k: m.value for k, m in jar.items()}


def _portable_cookie(value, secure, max_age):
    attrs = f'{PORTABLE}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax'
    return (attrs + ('; Secure' if secure else '')).encode('latin-1')


class PortableSessionMiddleware:
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.inner(scope, receive, send)
        path, method = scope.get('path', ''), scope.get('method', 'GET')
        cookies = _cookies(scope)
        if cookies.get('le_session') and cookies.get(PORTABLE):
            restore_session(cookies['le_session'], cookies[PORTABLE])
        secure = scope.get('scheme') == 'https' or any(
            n == b'x-forwarded-proto' and v == b'https' for n, v in scope.get('headers', []))
        if path == '/api/logout' and method == 'POST':
            async def send_logout(message):
                if message['type'] == 'http.response.start':
                    message.setdefault('headers', []).append((b'set-cookie', _portable_cookie('', secure, 0)))
                await send(message)
            return await self.inner(scope, receive, send_logout)
        if not (path == '/api/login' and method == 'POST'):
            return await self.inner(scope, receive, send)
        start, chunks = None, []

        async def send_login(message):
            nonlocal start
            if message['type'] == 'http.response.start':
                start = message
                return
            chunks.append(message.get('body', b''))
            if message.get('more_body'):
                return
            headers = list(start.get('headers', []))
            if start['status'] == 200:
                token = None
                for n, v in headers:
                    if n == b'set-cookie' and v.startswith(b'le_session='):
                        token = v.split(b';', 1)[0].split(b'=', 1)[1].decode('latin-1').strip('"')
                if token:
                    token_hash = hashlib.sha256(token.encode()).hexdigest()
                    with _connect() as db:
                        row = db.execute('SELECT user_id,csrf,expires_at FROM sessions WHERE token_hash=?', (token_hash,)).fetchone()
                    if row:
                        headers.append((b'set-cookie', _portable_cookie(
                            sign_session(token_hash, row['user_id'], row['csrf'], row['expires_at']), secure, 8 * 3600)))
            await send({**start, 'headers': headers})
            await send({'type': 'http.response.body', 'body': b''.join(chunks)})

        return await self.inner(scope, receive, send_login)


app = PortableSessionMiddleware(_server.app)
