"""Ver.3.5 remote QA: run the full business flow against a deployed demo URL.

Fictional data only. Never sends email, never touches a bank. Intended for the
Vercel demo (`lei-style-payment-demo`), which forces DEMO_MODE=1 / EMAIL_MODE=dry_run.

Usage:
  LEI_BASE_URL=https://lei-style-payment-demo.vercel.app \
  VERCEL_AUTOMATION_BYPASS_SECRET=... \
  python tests/remote_e2e_v35.py --period 2026-11 --report out.json

The bypass secret is read from the environment only and never printed or stored.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import time
import zipfile

import httpx

PASSWORD = 'Demo-Only!2026'
PNG = b'\x89PNG\r\n\x1a\n' + b'LEI-QA-FICTIONAL' * 4


class Run:
    def __init__(self, base, bypass):
        self.base = base.rstrip('/')
        self.headers = {'x-vercel-protection-bypass': bypass} if bypass else {}
        self.results = []
        self.clients = {}

    def client(self, who):
        if who not in self.clients:
            c = httpx.Client(base_url=self.base, headers=dict(self.headers), timeout=60, follow_redirects=False)
            r = c.post('/api/login', json={'login': who, 'password': PASSWORD})
            self.check(f'login:{who}', r.status_code == 200, r)
            if r.status_code == 200:
                c.headers['x-csrf-token'] = r.json()['csrf']
            self.clients[who] = c
        return self.clients[who]

    def check(self, name, ok, resp=None, note=''):
        item = {'check': name, 'ok': bool(ok)}
        if resp is not None:
            item['status'] = resp.status_code
            if not ok:
                item['body'] = resp.text[:300]
        if note:
            item['note'] = note
        self.results.append(item)
        print(('PASS ' if ok else 'FAIL ') + name + (f' [{resp.status_code}]' if resp is not None else '') + (f' {note}' if note else ''), flush=True)
        return ok

    def req(self, who, method, path, expect=200, name=None, **kw):
        r = getattr(self.client(who), method)(path, **kw)
        exp = expect if isinstance(expect, (list, tuple, set)) else [expect]
        self.check(name or f'{who} {method.upper()} {path.split("?")[0]} -> {exp}', r.status_code in exp, r)
        return r


def csv_for(case, statement, amount):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['staff_id', 'period', 'business', 'workdays', 'verified_results', 'approved_expenses_yen', 'planned_net_yen'])
    w.writerow([case['user_id'], case['period'], case['business'], statement['workdays'], statement['verified_results'],
                statement['approved_expenses_yen'], amount])
    return buf.getvalue().encode('utf-8')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--period', required=True, help='Month without existing staff01 case, e.g. 2026-11')
    ap.add_argument('--report', default=None)
    ap.add_argument('--consistency-rounds', type=int, default=40)
    a = ap.parse_args()
    base = os.environ.get('LEI_BASE_URL', 'https://lei-style-payment-demo.vercel.app')
    run = Run(base, os.environ.get('VERCEL_AUTOMATION_BYPASS_SECRET', ''))
    P = a.period
    t0 = time.time()

    # 0. Vercel Authentication still blocks anonymous visitors.
    anon = httpx.get(base + '/health', timeout=30, follow_redirects=False)
    run.check('anonymous request blocked by Vercel Authentication', anon.status_code in (302, 401, 403), anon)

    # 1. Five roles log in; session reports the expected role.
    expect_role = {'owner01': ('admin', True, False), 'admin01': ('admin', False, False), 'viewer01': ('admin', False, True),
                   'staff01': ('staff', False, False), 'staff02': ('staff', False, False)}
    for who, (role, owner, observer) in expect_role.items():
        r = run.req(who, 'get', '/api/session', name=f'{who} session')
        if r.status_code == 200:
            u = r.json()['user']
            run.check(f'{who} role={role} owner={owner} observer={observer}',
                      u['role'] == role and bool(u['owner']) == owner and bool(u['observer_only']) == observer)

    # 1b. Permission matrix (server side, not only hidden UI).
    run.req('viewer01', 'get', f'/api/management/summary?period={P}', 200, 'viewer can read aggregate summary')
    run.req('viewer01', 'get', '/api/cases', 403, 'viewer cannot list cases')
    run.req('viewer01', 'get', '/api/archive?year=2026', 403, 'viewer cannot export archive')
    run.req('staff01', 'get', f'/api/management/summary?period={P}', 403, 'staff cannot read management summary')
    run.req('staff01', 'get', '/api/admin/audit', 403, 'staff cannot read audit log')
    run.req('admin01', 'get', '/api/owner/email/recipients', 403, 'non-owner admin cannot manage email recipients')
    run.req('viewer01', 'get', '/api/owner/email/queue', 403, 'viewer cannot read the email queue')
    s = run.req('owner01', 'get', '/api/me/email', 200, 'email status readable')
    if s.status_code == 200:
        run.check('email stays dry_run (no live send)', s.json().get('mode') == 'dry_run' and not s.json().get('live_ready'))
    run.req('owner01', 'get', '/api/management/line/status', 404, 'LINE API removed')

    # 2. Claim: workdays, performance, evidence, transport (car / transit / pass), submit.
    r = run.req('staff01', 'post', '/api/cases', json={'period': P, 'business': '通信事業'}, name='staff01 create case')
    cid = r.json().get('id') if r.status_code == 200 else None
    if not cid:
        print('cannot continue without a case'); return finish(run, a, t0)
    for d in (3, 5, 7):
        run.req('staff01', 'post', f'/api/cases/{cid}/workdays', json={'work_date': f'{P}-{d:02d}'}, name=f'workday {d}')
    run.req('staff01', 'post', f'/api/cases/{cid}/workdays', 409, json={'work_date': f'{P}-03'}, name='duplicate workday rejected')
    run.req('staff01', 'post', f'/api/cases/{cid}/workdays', 422, json={'work_date': '2025-01-03'}, name='workday outside month rejected')
    run.req('staff01', 'post', f'/api/cases/{cid}/performances', json={'kind': '成約', 'result_ref': 'QA-FICTIONAL-001', 'count': 3}, name='performance added')
    run.req('staff01', 'post', '/api/evidence', 415, data={'case_id': cid}, files={'file': ('fake.pdf', b'NOT-A-PDF', 'application/pdf')}, name='fake PDF evidence rejected')
    ev = run.req('staff01', 'post', '/api/evidence', data={'case_id': cid}, files={'file': ('receipt.png', PNG, 'image/png')}, name='evidence PNG uploaded')
    eid = ev.json().get('id') if ev.status_code == 200 else None
    base_exp = {'travel_date': f'{P}-05', 'origin': '名駅', 'destination': '訪問先A', 'purpose': '商談', 'evidence_id': eid}
    run.req('staff01', 'post', f'/api/cases/{cid}/expenses', json={**base_exp, 'kind': 'car', 'km': '42', 'toll_yen': 500, 'parking_yen': 300}, name='car expense (km x rate + toll + parking)')
    run.req('staff01', 'post', f'/api/cases/{cid}/expenses', json={**base_exp, 'kind': 'transit', 'amount_yen': 420}, name='transit expense')
    run.req('staff01', 'post', f'/api/cases/{cid}/submit', name='claim submitted')

    # 5. Evidence visibility.
    if eid:
        run.req('staff01', 'get', f'/api/evidence/{eid}', 200, 'owner of claim can view evidence')
        run.req('staff02', 'get', f'/api/evidence/{eid}', 404, 'other staff cannot view evidence')
        run.req('viewer01', 'get', f'/api/evidence/{eid}', 403, 'viewer cannot view evidence')
        run.req('admin01', 'get', f'/api/evidence/{eid}', 200, 'admin can view evidence')
    run.req('staff02', 'get', f'/api/cases/{cid}', 404, 'other staff cannot open the case')

    # 3. Review, calculation, independent CSV reconciliation, mismatch, approvals.
    d = run.req('admin01', 'get', f'/api/cases/{cid}', name='admin opens case').json()
    for p in d.get('performances', []):
        run.req('admin01', 'post', f'/api/admin/performances/{p["id"]}/verify', name='performance verified')
    for e in d.get('expenses', []):
        run.req('admin01', 'post', f'/api/admin/expenses/{e["id"]}/approve', name=f'expense approved ({e.get("kind")})')
    calc = run.req('admin01', 'post', f'/api/admin/cases/{cid}/calculate', name='calculation (existing domain.py)')
    st = calc.json().get('statement', {}) if calc.status_code == 200 else {}
    case = run.req('admin01', 'get', f'/api/cases/{cid}').json().get('case', {})
    run.req('admin01', 'post', f'/api/admin/cases/{cid}/accounting-accept', 409,
            json={'confirmed_amount_yen': st.get('planned_net_yen', 0), 'source_ref': 'MANUALLY-TYPED'}, name='manual amount without CSV rejected')
    bad = run.req('admin01', 'post', '/api/admin/reconciliation/import-csv',
                  files={'file': ('QA-MISMATCH.csv', csv_for(case, st, st.get('planned_net_yen', 0) + 1), 'text/csv')}, name='CSV (+1 yen) imported')
    if bad.status_code == 200:
        r = run.req('admin01', 'post', f'/api/admin/cases/{cid}/accounting-accept',
                    json={'confirmed_amount_yen': st['planned_net_yen'] + 1, 'source_ref': bad.json()['source_ref']}, name='accept with mismatching CSV')
        run.check('1-yen difference detected', r.status_code == 200 and r.json().get('mismatch') and r.json().get('difference_yen') == 1, r)
        st2 = run.req('admin01', 'get', f'/api/cases/{cid}').json().get('case', {}).get('status')
        run.check('case stays needs_reconciliation after mismatch', st2 == 'needs_reconciliation', note=str(st2))
    good = run.req('admin01', 'post', '/api/admin/reconciliation/import-csv',
                   files={'file': ('QA-MATCH.csv', csv_for(case, st, st.get('planned_net_yen', 0)), 'text/csv')}, name='CSV (exact) imported')
    if good.status_code == 200:
        r = run.req('admin01', 'post', f'/api/admin/cases/{cid}/accounting-accept',
                    json={'confirmed_amount_yen': st['planned_net_yen'], 'source_ref': good.json()['source_ref']}, name='accounting accepted after repair')
        run.check('reconciliation ok', r.status_code == 200 and r.json().get('ok'), r)
    c = run.req('staff01', 'get', f'/api/cases/{cid}').json().get('case', {})
    run.req('owner01', 'post', f'/api/owner/cases/{cid}/approve', 409, json={'revision': c.get('revision'), 'calc_hash': c.get('calc_hash')}, name='owner cannot approve before staff')
    run.req('staff01', 'post', f'/api/cases/{cid}/staff-approve', 409, json={'revision': (c.get('revision') or 1) - 1, 'calc_hash': c.get('calc_hash')}, name='stale revision approval rejected')
    run.req('staff01', 'post', f'/api/cases/{cid}/staff-approve', json={'revision': c.get('revision'), 'calc_hash': c.get('calc_hash')}, name='staff approved (same revision/hash)')
    run.req('admin01', 'post', f'/api/owner/cases/{cid}/approve', 403, json={'revision': c.get('revision'), 'calc_hash': c.get('calc_hash')}, name='non-owner admin cannot owner-approve')
    run.req('owner01', 'post', f'/api/owner/cases/{cid}/approve', json={'revision': c.get('revision'), 'calc_hash': c.get('calc_hash')}, name='owner approved')

    # 4. Transfer record (external), receipt confirmation, history exports.
    net = st.get('planned_net_yen', 0)
    run.req('admin01', 'post', f'/api/admin/cases/{cid}/schedule', json={'scheduled_date': f'{P}-28'}, name='transfer scheduled')
    run.req('admin01', 'post', f'/api/admin/cases/{cid}/payments', json={'event_type': 'transfer', 'amount_yen': net, 'paid_on': f'{P}-28', 'reference': 'QA-TRF-0001'}, name='transfer recorded')
    run.req('admin01', 'post', f'/api/admin/cases/{cid}/payments', 409, json={'event_type': 'transfer', 'amount_yen': net, 'paid_on': f'{P}-28', 'reference': 'QA-TRF-0001'}, name='duplicate transfer rejected')
    r = run.req('staff01', 'post', f'/api/cases/{cid}/receipt', json={'received_yen': net, 'received_on': f'{P}-28'}, name='receipt confirmed')
    run.check('case complete', r.status_code == 200 and r.json().get('status') == 'complete', r)
    pdf = run.req('staff01', 'get', f'/api/cases/{cid}/statement.pdf', name='statement PDF')
    run.check('statement is a PDF', pdf.content[:4] == b'%PDF')
    year = P[:4]
    arc = run.req('staff01', 'get', f'/api/archive?year={year}', name='archive JSON')
    run.check('archive lists the case', any(x.get('case', {}).get('id') == cid for x in arc.json().get('cases', [])) if arc.status_code == 200 else False)
    cs = run.req('staff01', 'get', f'/api/archive?year={year}&format=csv', name='archive CSV')
    run.check('archive CSV has rows', '通信事業' in cs.content.decode('utf-8', 'replace'))
    run.check('archive PDF', run.req('staff01', 'get', f'/api/archive?year={year}&format=pdf', name='archive PDF').content[:4] == b'%PDF')
    z = run.req('staff01', 'get', f'/api/archive?year={year}&format=zip', name='archive ZIP')
    if z.status_code == 200:
        names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
        run.check('ZIP holds PDF and CSV', any(n.endswith('.pdf') for n in names) and any(n.endswith('.csv') for n in names))
    run.req('staff02', 'get', f'/api/cases/{cid}/statement.pdf', 404, 'other staff cannot download statement')
    m = run.req('owner01', 'get', f'/api/management/summary?period={P}', name='summary after completion')
    if m.status_code == 200:
        sm = m.json()['summary']
        run.check('summary counts the completed case', sm.get('complete', 0) >= 1 and sm.get('receipt_confirmed', 0) >= 1, note=json.dumps({k: sm.get(k) for k in ('total', 'submitted', 'matched', 'complete')}))

    # 6. Persistence/consistency across serverless instances (sessions + data in /tmp SQLite).
    lost, stale = 0, 0
    for i in range(a.consistency_rounds):
        r1 = run.clients['staff01'].get('/api/session')
        r2 = run.clients['staff01'].get(f'/api/cases/{cid}')
        lost += r1.status_code != 200
        stale += r2.status_code != 200 or r2.json().get('case', {}).get('status') != 'complete'
    run.check(f'session survives {a.consistency_rounds} sequential requests', lost == 0, note=f'lost={lost}')
    run.check(f'data visible on {a.consistency_rounds} sequential requests', stale == 0, note=f'stale={stale}')
    return finish(run, a, t0)


def finish(run, a, t0):
    passed = sum(r['ok'] for r in run.results)
    out = {'base': run.base, 'period': a.period, 'passed': passed, 'failed': len(run.results) - passed,
           'seconds': round(time.time() - t0, 1), 'results': run.results}
    print(f'\n{passed}/{len(run.results)} passed in {out["seconds"]}s')
    if a.report:
        with open(a.report, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    return 0 if out['failed'] == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
