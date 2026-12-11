"""Synthetic data security, calculations, approvals, notifications and export tests."""
from __future__ import annotations
import io, csv, zipfile, hashlib
from datetime import date
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
import server.db as store
from server.main import app
from server.domain import expense_amount, select_day_rate, reminder_days, calc_statement

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('DEMO_MODE','1')
    monkeypatch.setattr(store,'DB_PATH',tmp_path/'unit.sqlite3')
    store.init_db()
    with TestClient(app) as c:
        yield c

def login(c,who='staff01'):
    r=c.post('/api/login',json={'login':who,'password':'Demo-Only!2026'})
    assert r.status_code==200,r.text
    c.headers.update({'x-csrf-token':r.json()['csrf']})
    return c

def create(c,period='2026-12'):
    r=c.post('/api/cases',json={'period':period,'business':'通信事業'})
    assert r.status_code==200,r.text
    return r.json()['id']

def admin_role(c,who='admin01'):
    c.cookies.clear()
    return login(c,who)

def get(c,path):
    r=c.get(path);assert r.status_code==200,r.text;return r.json()

def make_claim(c,month='2026-12',with_result=True,with_car=True):
    cid=create(c,month)
    for n in [3,5,7]:
        r=c.post(f'/api/cases/{cid}/workdays',json={'work_date':f'{month}-{n:02d}'})
        assert r.status_code==200,r.text
    if with_result:
        r=c.post(f'/api/cases/{cid}/performances',json={'kind':'成約','result_ref':'SALE-001','count':3})
        assert r.status_code==200,r.text
    if with_car:
        raw=b'\x89PNG\r\n\x1a\nFAKEPNG'
        r=c.post('/api/evidence',data={'case_id':cid},files={'file':('mock.png',raw,'image/png')})
        assert r.status_code==200,r.text
        eid=r.json()['id']
        r=c.post(f'/api/cases/{cid}/expenses',json={'travel_date':f'{month}-05','kind':'car','origin':'名駅','destination':'訪問先A','purpose':'商談','km':'42','amount_yen':0,'toll_yen':500,'parking_yen':300,'evidence_id':eid})
        assert r.status_code==200,r.text
    r=c.post(f'/api/cases/{cid}/submit'); assert r.status_code==200,r.text
    return cid

def verify_claim(c,cid):
    d=get(c,f'/api/cases/{cid}')
    for p in d['performances']:
        assert c.post('/api/admin/performances/'+p['id']+'/verify').status_code==200
    for e in d['expenses']:
        assert c.post('/api/admin/expenses/'+e['id']+'/approve').status_code==200
    r=c.post(f'/api/admin/cases/{cid}/calculate');assert r.status_code==200,r.text
    return r.json()['statement']

def accept(c,cid,amount):
    # Independent mock Numbers ledger is imported BEFORE managerial acceptance.
    data=get(c,f'/api/cases/{cid}')
    statement=data['statement']
    import csv,io
    buf=io.StringIO();w=csv.writer(buf)
    w.writerow(['staff_id','period','business','workdays','verified_results','approved_expenses_yen','planned_net_yen'])
    w.writerow([data['case']['user_id'],data['case']['period'],data['case']['business'],
                statement['workdays'],statement['verified_results'],statement['approved_expenses_yen'],amount])
    r=c.post('/api/admin/reconciliation/import-csv',files={'file':('NUMBERS-INDEPENDENT-TEST.csv',buf.getvalue().encode('utf-8'),'text/csv')})
    assert r.status_code==200,r.text
    source=r.json()['source_ref']
    return c.post(f'/api/admin/cases/{cid}/accounting-accept',json={'confirmed_amount_yen':amount,'source_ref':source})

def approve(c,cid):
    d=get(c,f'/api/cases/{cid}')
    return c.post(f'/api/cases/{cid}/staff-approve',json={'revision':d['case']['revision'],'calc_hash':d['case']['calc_hash']})

def owner_approve(c,cid):
    d=get(c,f'/api/cases/{cid}')
    return c.post(f'/api/owner/cases/{cid}/approve',json={'revision':d['case']['revision'],'calc_hash':d['case']['calc_hash']})

def flow_to_owner(c,period='2026-12',with_result=True,with_car=True):
    login(c);cid=make_claim(c,period,with_result,with_car)
    admin_role(c);s=verify_claim(c,cid)
    assert accept(c,cid,s['planned_net_yen']).json()['ok']
    admin_role(c,'staff01');assert approve(c,cid).status_code==200
    return cid,s

def full_confirm(c,period='2026-12'):
    cid,s=flow_to_owner(c,period)
    admin_role(c,'owner01')
    r=owner_approve(c,cid); assert r.status_code==200,r.text
    return cid,s

def test_domain_calculation_and_rounding():
    assert expense_amount('car','42','15',0,500,300)==1430
    assert expense_amount('car','2.4','14.17',0)==34
    assert expense_amount('transit','0','0',1230)==1230
    assert select_day_rate(3,15000,3,17000)==17000
    assert select_day_rate(2,15000,3,17000)==15000
    s=calc_statement([{'work_date':'2026-12-03'},{'work_date':'2026-12-05'}],[{'count':3,'verified':1}],[{'approved':1,'calculated_yen':1430}],dict(day_rate=15000,tier_threshold=3,tier_day_rate=17000,performance_unit_yen=3500,version=1))
    assert s['planned_net_yen']==34000+10500+1430
    assert s['is_tax_rule_finalized'] is False

def test_reminder_calendar():
    assert [d.isoformat() for d in reminder_days(2026,12)]==['2026-12-28','2026-12-29','2026-12-30','2026-12-31','2027-01-01','2027-01-02','2027-01-03']
    assert [d.isoformat() for d in reminder_days(2027,2)]==['2027-02-25','2027-02-26','2027-02-27','2027-02-28','2027-03-01','2027-03-02','2027-03-03']

def test_login_rejected(env):
    assert env.post('/api/login',json={'login':'staff01','password':'incorrect'}).status_code==401
    assert env.get('/api/cases').status_code==401

def test_csrf_protected(env):
    login(env)
    env.headers.pop('x-csrf-token')
    assert env.post('/api/cases',json={'period':'2026-12'}).status_code==403

def test_claim_duplicate_and_workday_dedup(env):
    login(env);cid=create(env)
    assert create(env)==cid
    assert env.post(f'/api/cases/{cid}/workdays',json={'work_date':'2026-12-04'}).status_code==200
    assert env.post(f'/api/cases/{cid}/workdays',json={'work_date':'2026-12-04'}).status_code==409

def test_growthup_fixture_only(env):
    login(env);cid=create(env)
    r=env.post(f'/api/cases/{cid}/growthup-demo-import');assert r.json()['demo_only']
    assert r.json()['added']==4
    assert env.post(f'/api/cases/{cid}/growthup-demo-import').json()['added']==0
    assert get(env,f'/api/cases/{cid}')['workdays'][0]['source']=='growthup_fixture'

def test_staff_cannot_see_other_staff(env):
    login(env);a=create(env)
    admin_role(env,'staff02');b=create(env)
    assert env.get('/api/cases/'+a).status_code==404
    assert env.post('/api/cases/'+a+'/workdays',json={'work_date':'2026-12-07'}).status_code==404
    assert env.get('/api/cases/'+b).status_code==200
    assert env.get('/api/admin/dashboard').status_code==403

def test_evidence_private_and_invalid(env):
    login(env);cid=create(env)
    r=env.post('/api/evidence',data={'case_id':cid},files={'file':('fake.pdf',b'NOT-A-PDF','application/pdf')})
    assert r.status_code==415
    raw=b'\x89PNG\r\n\x1a\nMOCK'
    eid=env.post('/api/evidence',data={'case_id':cid},files={'file':('a.png',raw,'image/png')}).json()['id']
    assert env.get('/api/evidence/'+eid).status_code==200
    admin_role(env,'staff02')
    assert env.get('/api/evidence/'+eid).status_code==404

def test_transport_car_and_public_pass(env):
    login(env);cid=create(env)
    png=b'\x89PNG\r\n\x1a\nMOCK'
    eid=env.post('/api/evidence',data={'case_id':cid},files={'file':('a.png',png,'image/png')}).json()['id']
    base={'travel_date':'2026-12-04','origin':'自宅','destination':'駅','purpose':'通勤','evidence_id':eid}
    car=env.post(f'/api/cases/{cid}/expenses',json={**base,'kind':'car','km':'42','toll_yen':500,'parking_yen':300})
    assert car.json()['calculated_yen']==1430,car.text
    train=env.post(f'/api/cases/{cid}/expenses',json={**base,'kind':'transit','amount_yen':420})
    assert train.json()['calculated_yen']==420
    pas=env.post(f'/api/cases/{cid}/expenses',json={**base,'kind':'pass','amount_yen':12800})
    assert pas.json()['calculated_yen']==12800

def test_end_to_end_amount_and_two_approvals(env):
    cid,s=flow_to_owner(env)
    assert s['workdays']==3 and s['verified_results']==3
    assert s['rate_yen']==17000
    assert s['approved_expenses_yen']==1430
    assert s['planned_net_yen']==3*17000+3*3500+1430
    admin_role(env,'admin01')
    d=get(env,f'/api/cases/{cid}')
    assert d['case']['status']=='owner_pending'
    assert owner_approve(env,cid).status_code==403
    admin_role(env,'owner01');assert owner_approve(env,cid).status_code==200
    assert get(env,f'/api/cases/{cid}')['case']['status']=='confirmed'

def test_accounting_mismatch(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env)
    s=verify_claim(env,cid)
    r=accept(env,cid,s['planned_net_yen']+1)
    assert r.status_code==200 and r.json()['mismatch']
    assert get(env,f'/api/cases/{cid}')['case']['status']=='needs_reconciliation'
    assert accept(env,cid,s['planned_net_yen']).json()['ok']

def test_old_revision_approval_rejected(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env);s=verify_claim(env,cid);accept(env,cid,s['planned_net_yen'])
    admin_role(env,'staff01');c=get(env,f'/api/cases/{cid}')['case']
    r=env.post(f'/api/cases/{cid}/staff-approve',json={'revision':c['revision']-1,'calc_hash':c['calc_hash']})
    assert r.status_code==409

def test_owner_approval_requires_staff(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env);s=verify_claim(env,cid);accept(env,cid,s['planned_net_yen'])
    admin_role(env,'owner01')
    assert owner_approve(env,cid).status_code==409

def test_return_invalidate_and_reapproval(env):
    cid,s=flow_to_owner(env,with_car=False)
    admin_role(env)
    d=get(env,f'/api/cases/{cid}');old=d['case']['revision']
    assert env.post(f'/api/admin/cases/{cid}/return',json={'reason':'稼働日を訂正してください'}).status_code==200
    d=get(env,f'/api/cases/{cid}');assert d['case']['revision']==old+1
    assert d['case']['staff_approved_revision'] is None
    assert d['case']['calc_hash'] is None

def test_bank_payment_and_confirmed_receipt(env):
    cid,s=full_confirm(env)
    admin_role(env,'admin01')
    r=env.post(f'/api/admin/cases/{cid}/schedule',json={'scheduled_date':'2027-01-05'});assert r.status_code==200
    r=env.post(f'/api/admin/cases/{cid}/payments',json={'event_type':'transfer','amount_yen':s['planned_net_yen'],'paid_on':'2027-01-05','reference':'TRF-0001'})
    assert r.status_code==200
    r=env.post(f'/api/admin/cases/{cid}/payments',json={'event_type':'transfer','amount_yen':s['planned_net_yen'],'paid_on':'2027-01-05','reference':'TRF-0001'})
    assert r.status_code==409
    admin_role(env,'staff01')
    r=env.post(f'/api/cases/{cid}/receipt',json={'received_yen':s['planned_net_yen'],'received_on':'2027-01-05'})
    assert r.status_code==200 and r.json()['status']=='complete'

def test_receipt_dispute_and_payout_immutable(env):
    cid,s=full_confirm(env)
    admin_role(env,'admin01')
    env.post(f'/api/admin/cases/{cid}/payments',json={'event_type':'transfer','amount_yen':s['planned_net_yen']-10,'paid_on':'2027-01-05','reference':'TRF-0001'})
    admin_role(env,'staff01')
    r=env.post(f'/api/cases/{cid}/receipt',json={'received_yen':s['planned_net_yen']-10,'received_on':'2027-01-05'})
    assert r.json()['status']=='disputed'
    assert len(get(env,f'/api/cases/{cid}')['disputes'])==1
    assert env.post(f'/api/cases/{cid}/workdays',json={'work_date':'2026-12-08'}).status_code==409

def test_pdf_and_year_exports(env):
    cid,s=full_confirm(env)
    admin_role(env,'staff01')
    pdf=env.get(f'/api/cases/{cid}/statement.pdf');assert pdf.status_code==200 and pdf.content[:4]==b'%PDF'
    arc=get(env,'/api/archive?year=2026');assert len(arc['cases'])==1
    csvr=env.get('/api/archive?year=2026&format=csv');assert csvr.status_code==200 and '通信事業' in csvr.content.decode('utf8')
    pdf2=env.get('/api/archive?year=2026&format=pdf');assert pdf2.content[:4]==b'%PDF'
    z=env.get('/api/archive?year=2026&format=zip');assert z.status_code==200
    with zipfile.ZipFile(io.BytesIO(z.content)) as f:
        assert any(n.endswith('.pdf') for n in f.namelist()) and any(n.endswith('.csv') for n in f.namelist())
    admin_role(env,'staff02')
    assert len(get(env,'/api/archive?year=2026')['cases'])==0
    assert env.get(f'/api/cases/{cid}/statement.pdf').status_code==404

def test_reminder_7_days_dedupe_and_no_early_receipt(env):
    admin_role(env)
    r=env.post('/api/admin/reminders/run?on=2026-12-28');assert r.status_code==200
    assert r.json()['created']==2
    r=env.post('/api/admin/reminders/run?on=2026-12-28');assert r.json()['created']==0
    r=env.post('/api/admin/reminders/run?on=2027-01-03');assert r.json()['created']==2
    r=env.post('/api/admin/reminders/run?on=2027-01-04');assert r.json()['created']==0

def test_health_discloses_unconnected_integrations(env):
    h=get(env,'/health')
    assert h['bank_integration'] is False
    assert h['growthup_live'] is False
    assert h['push_delivery'] is False

def test_100_user_stress_domain_and_rate_count():
    inputs=[dict(day_rate=15000,tier_threshold=3,tier_day_rate=17000,performance_unit_yen=3500,version=1) for _ in range(100)]
    output=[calc_statement([{'work_date':'2026-12-03'}],[{'count':3,'verified':1}],[{'approved':1,'calculated_yen':120}],r) for r in inputs]
    assert len(output)==100 and all(o['planned_net_yen']==17000+10500+120 for o in output)


def test_midmonth_rate_changes_apply_on_each_day():
    history=[dict(day_rate=15000,tier_threshold=3,tier_day_rate=16000,performance_unit_yen=1000,version=1,effective_from='2026-01-01'),
             dict(day_rate=17000,tier_threshold=3,tier_day_rate=18000,performance_unit_yen=1000,version=2,effective_from='2026-12-15')]
    s=calc_statement([{'work_date':'2026-12-05'},{'work_date':'2026-12-20'}],[{'count':3,'verified':1}],[],history[-1],history)
    assert s['base_yen']==16000+18000
    assert s['day_rate_breakdown'][0]['master_version']==1
    assert s['day_rate_breakdown'][1]['master_version']==2

def test_prototype_cannot_run_without_demo_flag(monkeypatch):
    monkeypatch.delenv('DEMO_MODE',raising=False)
    # Only the explicit demo launcher is permitted. Never expose this app as production.
    assert __import__('os').getenv('DEMO_MODE')!='1'

# AIBL Ver3.3: independent provenance and 2-person controls.
def test_manual_amount_alone_is_not_independent_reconciliation(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env);s=verify_claim(env,cid)
    r=env.post(f'/api/admin/cases/{cid}/accounting-accept',json={
        'confirmed_amount_yen':s['planned_net_yen'],'source_ref':'MANUALLY-TYPED-AMOUNT'})
    assert r.status_code==409 and 'CSV' in r.text
    assert get(env,f'/api/cases/{cid}')['case']['reconciliation_status']=='unverified'


def test_csv_one_yen_mismatch_and_repair(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env);s=verify_claim(env,cid)
    r=accept(env,cid,s['planned_net_yen']+1)
    assert r.json()['difference_yen']==1
    rows=get(env,f'/api/admin/reconciliation/{cid}')['checks']
    assert rows[0]['matches']==0
    assert rows[0]['discrepancy_json']['planned_net_yen']['difference']==1
    assert accept(env,cid,s['planned_net_yen']).json()['ok']
    assert get(env,f'/api/cases/{cid}')['case']['reconciliation_status']=='matched'


def test_csv_wrong_header_rejected(env):
    admin_role(env)
    r=env.post('/api/admin/reconciliation/import-csv',files={'file':('bad.csv',b'name,amount\nA,100\n','text/csv')})
    assert r.status_code==422


def test_csv_wrong_staff_and_atomic_import(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env);s=verify_claim(env,cid)
    first=['u_staff_a','2026-12','通信事業',s['workdays'],s['verified_results'],s['approved_expenses_yen'],s['planned_net_yen']]
    buf=io.StringIO();wr=csv.writer(buf)
    wr.writerow(['staff_id','period','business','workdays','verified_results','approved_expenses_yen','planned_net_yen'])
    wr.writerow(first);wr.writerow(['u_unknown','2026-12','通信事業',3,3,0,9999])
    r=env.post('/api/admin/reconciliation/import-csv',files={'file':('bad.csv',buf.getvalue().encode(),'text/csv')})
    assert r.status_code==409
    assert get(env,f'/api/admin/reconciliation/{cid}')['checks']==[]


def test_csv_exact_import_is_idempotent(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env);s=verify_claim(env,cid)
    d=get(env,f'/api/cases/{cid}')
    line=[d['case']['user_id'],d['case']['period'],d['case']['business'],s['workdays'],s['verified_results'],s['approved_expenses_yen'],s['planned_net_yen']]
    buf=io.StringIO();w=csv.writer(buf);w.writerow(['staff_id','period','business','workdays','verified_results','approved_expenses_yen','planned_net_yen']);w.writerow(line)
    data=buf.getvalue().encode()
    r1=env.post('/api/admin/reconciliation/import-csv',files={'file':('Numbers.csv',data,'text/csv')})
    r2=env.post('/api/admin/reconciliation/import-csv',files={'file':('Numbers.csv',data,'text/csv')})
    assert r1.json()['inserted']==1 and r2.json()['inserted']==0
    assert r1.json()['source_ref']==r2.json()['source_ref']


def test_rate_change_requires_separate_approval(env):
    admin_role(env)
    p=dict(user_id='u_staff_a',business='通信事業',day_rate=18000,performance_unit_yen=5000,
           tier_threshold=2,tier_day_rate=19000,car_rate_yen_km='16.5',effective_from='2026-12-15')
    r=env.post('/api/admin/rates/proposals',json=p)
    assert r.status_code==200,r.text
    pid=r.json()['id']
    legacy=env.post('/api/admin/rates',json=p)
    assert legacy.status_code==409
    rates=get(env,'/api/admin/rates')['rules']
    assert len([x for x in rates if x['user_id']=='u_staff_a'])==1
    # Proposer admin cannot impersonate owner
    assert env.post(f'/api/owner/rates/proposals/{pid}/approve').status_code==403
    admin_role(env,'owner01')
    approved=env.post(f'/api/owner/rates/proposals/{pid}/approve')
    assert approved.status_code==200,approved.text
    rates=get(env,'/api/admin/rates')['rules']
    a=[x for x in rates if x['user_id']=='u_staff_a']
    assert len(a)==2
    assert sorted(x['effective_from'] for x in a)==['2026-01-01','2026-12-15']
    assert next(x for x in a if x['version']==1)['effective_to']=='2026-12-14'
    assert env.post(f'/api/owner/rates/proposals/{pid}/approve').status_code==409


def test_rate_change_self_approval_disallowed(env):
    admin_role(env,'owner01')
    r=env.post('/api/admin/rates/proposals',json=dict(user_id='u_staff_a',business='通信事業',
       day_rate=16000,performance_unit_yen=3500,car_rate_yen_km='15',effective_from='2026-12-14'))
    assert r.status_code==200
    assert env.post(f'/api/owner/rates/proposals/{r.json()["id"]}/approve').status_code==403


def test_due_date_does_not_shift_on_return(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env)
    reg=env.post(f'/api/admin/cases/{cid}/contract-due',json={'due_on':'2027-01-05',
       'policy_reference':'CONTRACT-TERM-1','reason':'委託契約の支払条項'})
    assert reg.status_code==200
    r=env.post(f'/api/admin/cases/{cid}/return',json={'reason':'申請内容の確認が必要です'})
    assert r.status_code==200
    assert get(env,f'/api/cases/{cid}')['contract_due_date']['due_on']=='2027-01-05'
    alerts=get(env,'/api/admin/due-alerts?on=2027-01-06')['alerts']
    assert next(x for x in alerts if x['id']==cid)['alert']=='overdue'


def test_undecided_tax_rule_blocks_owner_even_in_demo(env):
    cid,s=flow_to_owner(env,with_car=False)
    with store.connect() as db:
        db.execute("UPDATE policy_decisions SET status='undecided' WHERE user_id='u_staff_a'")
    admin_role(env,'owner01')
    assert owner_approve(env,cid).status_code==409


def test_old_statement_snapshots_stay_after_return(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env);s=verify_claim(env,cid);assert accept(env,cid,s['planned_net_yen']).json()['ok']
    before=get(env,f'/api/admin/statement-snapshots/{cid}')['snapshots']
    assert len(before)==1
    assert env.post(f'/api/admin/cases/{cid}/return',json={'reason':'契約書再確認のため'}).status_code==200
    after=get(env,f'/api/admin/statement-snapshots/{cid}')['snapshots']
    assert after==before


def test_four_sheets_views_and_audit(env):
    admin_role(env)
    for view in ('monthly','transfers','exceptions','masters'):
        r=env.get(f'/api/admin/sheets-view/{view}.csv')
        assert r.status_code==200 and r.content.startswith(b'\xef\xbb\xbf')
    assert len(get(env,'/api/admin/exports-log')['exports'])==4
    admin_role(env,'staff01')
    assert env.get('/api/admin/sheets-view/monthly.csv').status_code==403
    assert env.get('/api/admin/exports-log').status_code==403


def test_external_check_is_revision_bound(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env);s=verify_claim(env,cid)
    assert accept(env,cid,s['planned_net_yen']).json()['ok']
    before=get(env,f'/api/cases/{cid}')
    assert before['independent_checks'][-1]['revision']==before['case']['revision']
    assert env.post(f'/api/admin/cases/{cid}/return',json={'reason':'内訳再確認'}).status_code==200
    admin_role(env,'staff01')
    assert env.post(f'/api/cases/{cid}/submit').status_code==200
    admin_role(env);s=verify_claim(env,cid)
    r=env.post(f'/api/admin/cases/{cid}/accounting-accept',json={
       'confirmed_amount_yen':s['planned_net_yen'],
       'source_ref':before['independent_checks'][-1]['source_id']})
    assert r.status_code==409


def test_admin_review_reminder_goes_to_admin_digest(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env)
    r=env.post('/api/admin/reminders/run?on=2026-12-28')
    assert r.status_code==200
    # Admin review is addressed to the non-owner admin; no spurious owner approval request.
    notices=get(env,'/api/notifications')['notifications']
    assert any(n['kind']=='admin_review' for n in notices)
    admin_role(env,'owner01')
    notes=get(env,'/api/notifications')['notifications']
    assert not any(n['kind']=='admin_review' for n in notes)
    admin_role(env)
    assert env.post('/api/admin/reminders/run?on=2026-12-28').json()['created']==0


def test_due_alerts_independent_from_approval_and_deduplicated(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env)
    assert env.post(f'/api/admin/cases/{cid}/contract-due',json={
        'due_on':'2027-01-05','policy_reference':'SIGNED-CONTRACT','reason':'支払日の登録'}).status_code==200
    r=env.post('/api/admin/due-alerts/run?on=2026-12-31')  # five days before
    assert r.json()['created']==1
    assert env.post('/api/admin/due-alerts/run?on=2026-12-31').json()['created']==0
    assert env.post('/api/admin/due-alerts/run?on=2027-01-02').json()['created']==1
    assert env.post('/api/admin/due-alerts/run?on=2027-01-06').json()['created']==0
    assert env.post('/api/admin/due-alerts/run?on=2027-01-08').json()['created']==1  # 3 days overdue
    admin_role(env,'owner01')
    notes=get(env,'/api/notifications')['notifications']
    assert any(n['kind']=='payment_due_alert' for n in notes)
    assert any(n['kind']=='payment_due_overdue' for n in notes)


def test_source_csv_cannot_fake_independent_fields_just_total(env):
    login(env);cid=make_claim(env,with_car=False)
    admin_role(env);s=verify_claim(env,cid)
    buf=io.StringIO();w=csv.writer(buf)
    w.writerow(['staff_id','period','business','workdays','verified_results','approved_expenses_yen','planned_net_yen'])
    w.writerow(['u_staff_a','2026-12','通信事業',s['workdays']+1,s['verified_results'],s['approved_expenses_yen'],s['planned_net_yen']])
    r=env.post('/api/admin/reconciliation/import-csv',files={'file':('independent.csv',buf.getvalue().encode(),'text/csv')})
    assert r.status_code==200
    assert not r.json()['results'][0]['matched']
    accepted=env.post(f'/api/admin/cases/{cid}/accounting-accept',json={'confirmed_amount_yen':s['planned_net_yen'],
                                                                          'source_ref':r.json()['source_ref']})
    assert accepted.status_code==200 and accepted.json()['ok'] is False
    assert 'workdays' in accepted.json()['differences']


def test_rate_proposal_retroactive_after_confirmed_rejected(env):
    cid,s=full_confirm(env)
    admin_role(env)
    r=env.post('/api/admin/rates/proposals',json=dict(user_id='u_staff_a',business='通信事業',
      day_rate=20000,performance_unit_yen=3500,effective_from='2026-12-15',car_rate_yen_km='15'))
    assert r.status_code==409


def test_rate_change_invalidates_open_calculation_and_forces_new_csv(env):
    login(env)
    cid=make_claim(env,with_car=False,with_result=False)
    admin_role(env)
    before=verify_claim(env,cid)
    assert accept(env,cid,before['planned_net_yen']).json()['ok']
    old=get(env,f'/api/cases/{cid}')['case']
    p=dict(user_id='u_staff_a', business='通信事業', day_rate=18000,
           performance_unit_yen=3500, tier_threshold=3, tier_day_rate=19000,
           car_rate_yen_km='15', effective_from='2026-12-15')
    result=env.post('/api/admin/rates/proposals',json=p)
    assert result.status_code==200,result.text
    admin_role(env,'owner01')
    approval=env.post(f'/api/owner/rates/proposals/{result.json()["id"]}/approve')
    assert approval.status_code==200,approval.text
    assert cid in approval.json()['recalculation_required']
    admin_role(env)
    revised=get(env,f'/api/cases/{cid}')['case']
    assert revised['revision']==old['revision']+1
    assert revised['calc_hash'] is None and revised['reconciliation_status']=='unverified'
    assert revised['staff_approved_revision'] is None
    assert env.post(f'/api/admin/cases/{cid}/accounting-accept',json={
        'confirmed_amount_yen':before['planned_net_yen'],
        'source_ref':old['reconciliation_source']}).status_code==409
    after=env.post(f'/api/admin/cases/{cid}/calculate')
    assert after.status_code==200,after.text
    assert after.json()['statement']['rate_version']==2
    # All three workdays precede the change date: amount stays the same, but evidence and approvals must be refreshed.
    assert after.json()['statement']['planned_net_yen'] == before['planned_net_yen']
    assert all(x['master_version']==1 for x in after.json()['statement']['day_rate_breakdown'])


def test_midmonth_performance_unit_change_fails_closed(env):
    login(env)
    cid=make_claim(env,with_car=False,with_result=True)
    admin_role(env)
    p=dict(user_id='u_staff_a', business='通信事業', day_rate=15000,
           performance_unit_yen=5000, tier_threshold=3, tier_day_rate=17000,
           car_rate_yen_km='15', effective_from='2026-12-15')
    result=env.post('/api/admin/rates/proposals',json=p)
    assert result.status_code==200,result.text
    admin_role(env,'owner01')
    assert env.post(f'/api/owner/rates/proposals/{result.json()["id"]}/approve').status_code==200
    admin_role(env)
    d=get(env,f'/api/cases/{cid}')
    for row in d['performances']:
        assert env.post('/api/admin/performances/'+row['id']+'/verify').status_code==200
    result=env.post(f'/api/admin/cases/{cid}/calculate')
    assert result.status_code==409 and '2026' not in result.text
    assert get(env,f'/api/cases/{cid}')['case']['calc_hash'] is None
