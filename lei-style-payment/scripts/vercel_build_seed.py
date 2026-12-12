"""Build step for the Vercel demo: pre-create the fictional design-scenario DB.

Seeding hashes ~40 demo passwords, so doing it at build time keeps cold starts fast.
The runtime (vercel_app.py) copies this file to /tmp, or seeds again if the month changed.
"""
import datetime
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
period = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime('%Y-%m')
out = ROOT / 'build_seed' / f'design-{period}.sqlite3'
out.parent.mkdir(parents=True, exist_ok=True)
for suffix in ('', '-wal', '-shm'):
    Path(str(out) + suffix).unlink(missing_ok=True)
env = {**os.environ, 'DEMO_MODE': '1', 'LINE_MODE': 'dry_run', 'PAYMENT_DB_PATH': str(out), 'PYTHONPATH': str(ROOT)}
for key in ('LINE_ENABLE_LIVE_SEND', 'LINE_CHANNEL_ACCESS_TOKEN', 'LINE_CHANNEL_SECRET'):
    env.pop(key, None)
subprocess.run([sys.executable, str(ROOT / 'scripts' / 'seed_ui_design_scenario.py'), '--period', period], check=True, env=env, cwd=ROOT)
import sqlite3  # noqa: E402
with sqlite3.connect(out) as db:
    db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    db.execute('PRAGMA journal_mode=DELETE')
import secrets  # noqa: E402
key = out.parent / 'session_key'
key.write_text(secrets.token_hex(32))
key.chmod(0o644)  # function runtime may run as another user; not web-served
print(f'seeded {out}; session signing key generated for this build')
