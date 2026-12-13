"""Ver.3.5 UI-10: rebuild the approved design's FICTIONAL numbers through the real API.

Target (approved image, all synthetic): population 20, submitted 18, matched 16,
mismatch 1, unreconciled 3 (incl. 2 unsubmitted), staff-approved 15, owner-approved 14,
company transfer recorded 13, receipt confirmed 12, fully complete 12.

Everything goes through the existing HTTP API (calculation, CSV reconciliation,
approvals, payment records), so the dashboard numbers come from server aggregation,
never from UI constants. Never sends email, never touches a bank, never uses real people.

Example:
  DEMO_MODE=1 EMAIL_MODE=dry_run PAYMENT_DB_PATH=/tmp/lei-design.sqlite3 \
  PYTHONPATH=. python3 scripts/seed_ui_design_scenario.py --period 2026-11
Use a fresh database; existing cases are never removed or overwritten.
"""
import argparse
import csv
import io
import os
import re

from fastapi.testclient import TestClient
from server.main import app
from server import db as store

PASSWORD = 'Demo-Only!2026'


def seed(period):
    if os.getenv('DEMO_MODE') != '1' or os.getenv('EMAIL_MODE', 'dry_run') != 'dry_run':
        raise SystemExit('Only DEMO_MODE=1 and EMAIL_MODE=dry_run are supported.')
    if not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])', period):
        raise SystemExit('--period must be YYYY-MM')
    with TestClient(app) as client:
        def request(method, url, **kwargs):
            r = getattr(client, method)(url, **kwargs)
            if r.status_code != 200:
                raise RuntimeError(f'{method} {url} returned {r.status_code}: {r.text[:200]}')
            return r.json()

        def login(who):
            client.cookies.clear()
            result = request('post', '/api/login', json={'login': who, 'password': PASSWORD})
            client.headers['x-csrf-token'] = result['csrf']

        with store.connect() as db:
            if db.execute('SELECT 1 FROM cases LIMIT 1').fetchone():
                raise SystemExit('Existing cases found. Choose a fresh PAYMENT_DB_PATH; no data was removed.')
            # 18 additional fictional staff + the 2 built-in demo staff = population 20.
            for number in range(3, 21):
                uid, login_id = f'u_demo_{number:02d}', f'demo{number:02d}'
                db.execute('INSERT INTO users VALUES(?,?,?,?,?,?,1)',
                           (uid, login_id, f'サンプルスタッフ{number:02d}', 'staff', 0, store.hash_password(PASSWORD)))
                db.execute('INSERT INTO rate_rules VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                           ('rate_' + uid, uid, '通信事業', 15000, 3500, 3, 17000, '15', 1, '2026-01-01', None))
                db.execute('INSERT INTO policy_decisions VALUES(?,?,?,?,?,?,?)',
                           ('policy_' + uid, uid, '通信事業', 'demo_approved', 'SYNTHETIC UI ONLY', 'u_owner', store.now()))
        logins = ['staff01', 'staff02'] + [f'demo{n:02d}' for n in range(3, 21)]
        # Stage reached by case number (1-based):
        #  1-12 complete / 13 transfer recorded / 14 owner approved / 15 staff approved /
        #  16 accounting accepted / 17 CSV mismatch / 18 submitted only / 19 draft / 20 no case.
        for number, who in enumerate(logins, 1):
            if number == 20:
                continue
            login(who)
            cid = request('post', '/api/cases', json={'period': period})['id']
            for day in (3, 5, 7):
                request('post', f'/api/cases/{cid}/workdays', json={'work_date': f'{period}-{day:02d}'})
            if number == 19:
                continue
            request('post', f'/api/cases/{cid}/submit')
            if number == 18:
                continue
            login('admin01')
            statement = request('post', f'/api/admin/cases/{cid}/calculate')['statement']
            case = request('get', f'/api/cases/{cid}')['case']
            output = io.StringIO()
            writer = csv.writer(output)
            writer.writerow(['staff_id', 'period', 'business', 'workdays', 'verified_results',
                             'approved_expenses_yen', 'planned_net_yen'])
            amount = statement['planned_net_yen'] + (1000 if number == 17 else 0)
            writer.writerow([case['user_id'], period, case['business'], statement['workdays'], 0, 0, amount])
            imported = request('post', '/api/admin/reconciliation/import-csv',
                               files={'file': ('synthetic.csv', output.getvalue().encode(), 'text/csv')})
            if number == 17:
                continue
            request('post', f'/api/admin/cases/{cid}/accounting-accept',
                    json={'confirmed_amount_yen': amount, 'source_ref': imported['source_ref']})
            if number == 16:
                continue
            login(who)
            case = request('get', f'/api/cases/{cid}')['case']
            approval = {'revision': case['revision'], 'calc_hash': case['calc_hash']}
            request('post', f'/api/cases/{cid}/staff-approve', json=approval)
            if number == 15:
                continue
            login('owner01')
            request('post', f'/api/owner/cases/{cid}/approve', json=approval)
            if number == 14:
                continue
            request('post', f'/api/admin/cases/{cid}/schedule', json={'scheduled_date': period + '-09'})
            request('post', f'/api/admin/cases/{cid}/payments',
                    json={'event_type': 'transfer', 'amount_yen': amount, 'paid_on': period + '-09',
                          'reference': f'SYNTHETIC-DESIGN-{number:02d}'})
            if number == 13:
                continue
            login(who)
            request('post', f'/api/cases/{cid}/receipt', json={'received_yen': amount, 'received_on': period + '-09'})
        # Email notification settings (fictional reserved domains only; nothing is sent).
        # owner01 and staff01 are verified and on; viewer01 is verified and waits for the
        # owner's activation; everyone else has not registered an address yet.
        for who, address in (('owner01', 'owner01@example.com'), ('viewer01', 'viewer01@example.com'),
                             ('staff01', 'staff01@example.com')):
            login(who)
            code = request('post', '/api/me/email', json={'address': address})['demo_code']
            request('post', '/api/me/email/verify', json={'code': code})
            if who == 'staff01':
                request('post', '/api/me/email/active', json={'active': True})
        login('owner01')
        request('patch', '/api/owner/email/recipients/u_owner',
                json={'label': 'サンプル社長', 'scope_type': 'all', 'scope_business': None, 'active': True})
        request('patch', '/api/owner/email/recipients/u_viewer',
                json={'label': 'サンプル監督者', 'scope_type': 'business', 'scope_business': '通信事業', 'active': False})
        print(f'Synthetic design scenario created for {period}. No external messages or bank operations were performed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--period', required=True)
    seed(parser.parse_args().period)
