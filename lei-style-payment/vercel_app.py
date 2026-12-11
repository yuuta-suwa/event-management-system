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
TMP = Path('/tmp/lei-style-demo')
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

app = _server.app
