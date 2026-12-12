"""Vercel demo wrapper (vercel_app.py): safety settings and portable sessions (defect D-01).

Each check runs in a fresh interpreter so the wrapper's forced environment and /tmp
database never leak into the other tests.
"""
import os
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SCRIPT = textwrap.dedent(r'''
    import os, sys
    os.environ['LINE_ENABLE_LIVE_SEND'] = '1'
    os.environ['LINE_CHANNEL_ACCESS_TOKEN'] = 'should-be-removed'
    os.environ['LINE_MODE'] = 'live'
    import vercel_app
    from fastapi.testclient import TestClient
    from server.db import connect
    assert os.environ['DEMO_MODE'] == '1' and os.environ['LINE_MODE'] == 'dry_run'
    assert 'LINE_ENABLE_LIVE_SEND' not in os.environ and 'LINE_CHANNEL_ACCESS_TOKEN' not in os.environ
    assert os.environ['PAYMENT_DB_PATH'].startswith(os.environ['LEI_DEMO_TMP'])
    with TestClient(vercel_app.app, base_url='https://testserver') as c:
        r = c.post('/api/login', json={'login': 'owner01', 'password': 'Demo-Only!2026'})
        assert r.status_code == 200, r.text
        owner = dict(r.cookies); csrf = r.json()['csrf']
        assert 'le_portable' in owner and 'le_session' in owner
        def drop_sessions():   # simulate a request reaching another serverless instance
            with connect() as db: db.execute('DELETE FROM sessions')
        drop_sessions()
        c.cookies.clear()
        assert c.get('/api/session', cookies={'le_session': owner['le_session']}).status_code == 401
        assert c.get('/api/session', cookies=owner).status_code == 200            # restored
        drop_sessions()
        w = c.post('/api/owner/line/queue', cookies=owner, headers={'x-csrf-token': csrf},
                   json={'period': '2026-12', 'kind': 'daily'})
        assert w.status_code != 401, w.text                                         # CSRF restored too
        tampered = owner['le_portable'][:-4] + ('0000' if not owner['le_portable'].endswith('0000') else '1111')
        drop_sessions()
        assert c.get('/api/session', cookies={'le_session': owner['le_session'], 'le_portable': tampered}).status_code == 401
        r2 = c.post('/api/login', json={'login': 'staff01', 'password': 'Demo-Only!2026'})
        staff = dict(r2.cookies)
        drop_sessions()
        swap = {'le_session': staff['le_session'], 'le_portable': owner['le_portable']}
        assert c.get('/api/session', cookies=swap).status_code == 401                # cannot borrow another signature
        r3 = c.get('/api/session', cookies=staff)
        assert r3.status_code == 200 and r3.json()['user']['role'] == 'staff'
        out = c.post('/api/logout', cookies=staff, headers={'x-csrf-token': r2.json()['csrf']})
        assert out.status_code == 200 and 'le_portable=' in out.headers.get('set-cookie', '')
    print('OK')
''')


def test_vercel_wrapper_forces_safety_and_portable_sessions(tmp_path):
    env = {**os.environ, 'PYTHONPATH': str(ROOT), 'LEI_DEMO_TMP': str(tmp_path / 'demo'),
           'LEI_DEMO_SESSION_KEY': 'unit-test-key-not-secret'}
    r = subprocess.run([sys.executable, '-c', SCRIPT], cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
    assert r.returncode == 0 and r.stdout.strip().endswith('OK'), r.stdout[-2000:] + r.stderr[-3000:]
