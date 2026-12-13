"""Create synthetic UI scenarios through the actual application API. Never sends email.

Example: DEMO_MODE=1 PAYMENT_DB_PATH=/tmp/lei-ui-demo.sqlite3 PYTHONPATH=. python3 scripts/seed_ui_demo.py
Use a fresh database; existing cases are never removed or overwritten.
"""
import csv
import io
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from server.main import app
from server import db as store


def seed():
    if os.getenv('DEMO_MODE') != '1' or os.getenv('EMAIL_MODE', 'dry_run') != 'dry_run':
        raise SystemExit('Only DEMO_MODE=1 and EMAIL_MODE=dry_run are supported.')
    period = datetime.now(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m')
    with TestClient(app) as client:
        def request(method, url, **kwargs):
            r = getattr(client, method)(url, **kwargs)
            if r.status_code != 200:
                raise RuntimeError(f'{method} {url} returned {r.status_code}')
            return r.json()

        def login(who):
            client.cookies.clear()
            result = request('post', '/api/login', json={'login': who, 'password': 'Demo-Only!2026'})
            client.headers['x-csrf-token'] = result['csrf']

        with store.connect() as db:
            if db.execute('SELECT 1 FROM cases LIMIT 1').fetchone():
                raise SystemExit('Existing cases found. Choose a fresh PAYMENT_DB_PATH; no data was removed.')
            for number in range(3, 9):
                uid, login_id = f'u_demo_{number:02d}', f'demo{number:02d}'
                db.execute('INSERT INTO users VALUES(?,?,?,?,?,?,1)',
                           (uid, login_id, f'サンプルスタッフ{chr(64+number)}', 'staff', 0, store.hash_password('Demo-Only!2026')))
                db.execute('INSERT INTO rate_rules VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                           ('rate_'+uid, uid, '通信事業', 15000, 3500, 3, 17000, '15', 1, '2026-01-01', None))
                db.execute('INSERT INTO policy_decisions VALUES(?,?,?,?,?,?,?)',
                           ('policy_'+uid, uid, '通信事業', 'demo_approved', 'SYNTHETIC UI ONLY', 'u_owner', store.now()))
        logins = ['staff01', 'staff02', 'demo03', 'demo04', 'demo05', 'demo06', 'demo07']
        for number, who in enumerate(logins, 1):
            login(who)
            cid = request('post', '/api/cases', json={'period': period})['id']
            for day in (3, 5, 7):
                request('post', f'/api/cases/{cid}/workdays', json={'work_date': f'{period}-{day:02d}'})
            if number == 7:
                continue
            request('post', f'/api/cases/{cid}/submit')
            if number == 6:
                continue
            login('admin01')
            statement = request('post', f'/api/admin/cases/{cid}/calculate')['statement']
            case = request('get', f'/api/cases/{cid}')['case']
            output = io.StringIO()
            writer = csv.writer(output)
            writer.writerow(['staff_id', 'period', 'business', 'workdays', 'verified_results', 'approved_expenses_yen', 'planned_net_yen'])
            amount = statement['planned_net_yen'] + (1000 if number == 5 else 0)
            writer.writerow([case['user_id'], period, case['business'], statement['workdays'], 0, 0, amount])
            imported = request('post', '/api/admin/reconciliation/import-csv',
                               files={'file': ('synthetic.csv', output.getvalue().encode(), 'text/csv')})
            if number == 5:
                request('post', f'/api/admin/cases/{cid}/contract-due',
                        json={'due_on': period+'-05', 'policy_reference': 'SYNTHETIC-UI-DUE', 'reason': '期限表示の検証'})
                continue
            request('post', f'/api/admin/cases/{cid}/accounting-accept',
                    json={'confirmed_amount_yen': amount, 'source_ref': imported['source_ref']})
            if number == 4:
                continue
            login(who)
            case = request('get', f'/api/cases/{cid}')['case']
            approval = {'revision': case['revision'], 'calc_hash': case['calc_hash']}
            request('post', f'/api/cases/{cid}/staff-approve', json=approval)
            if number == 3:
                continue
            login('owner01')
            request('post', f'/api/owner/cases/{cid}/approve', json=approval)
            request('post', f'/api/admin/cases/{cid}/schedule', json={'scheduled_date': period+'-09'})
            request('post', f'/api/admin/cases/{cid}/payments',
                    json={'event_type': 'transfer', 'amount_yen': amount, 'paid_on': period+'-09', 'reference': 'SYNTHETIC-UI-'+str(number)})
            if number == 1:
                login(who)
                request('post', f'/api/cases/{cid}/receipt', json={'received_yen': amount, 'received_on': period+'-09'})
        login('viewer01')
        code = request('post', '/api/me/email', json={'address': 'viewer01@example.com'})['demo_code']
        request('post', '/api/me/email/verify', json={'code': code})
        login('owner01')
        request('patch', '/api/owner/email/recipients/u_viewer',
                json={'label': 'サンプル閲覧担当', 'scope_type': 'business', 'scope_business': '通信事業', 'active': False})
        print('Synthetic UI cases created. No external messages or bank operations were performed.')


if __name__ == '__main__':
    seed()
