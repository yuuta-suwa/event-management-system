"""LEI STYLE payment validation MVP. DEMO ONLY; no real banking or third-party connections."""
from __future__ import annotations
import os, secrets, hashlib, json, io, csv, re, zipfile, mimetypes
from calendar import monthrange
from decimal import Decimal
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from contextlib import asynccontextmanager
from typing import Any
from fastapi import FastAPI, Request, Depends, HTTPException, UploadFile, File, Form
from fastapi.responses import HTMLResponse, JSONResponse, Response, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from .db import init_db, connect, now, verify_password, audit, outbox, BASE
from . import db as store
from .domain import calc_statement, expense_amount, reminder_days, reminder_stage
from .external_csv import FIELDS, parse_independent_csv, differences, ExternalCsvError

WEB=BASE/'web'
STORAGE=BASE/'storage'/'evidences'
STORAGE.mkdir(parents=True, exist_ok=True)
@asynccontextmanager
async def lifespan(app):
    if os.getenv('DEMO_MODE')!='1':
        raise RuntimeError('Safety stop: this prototype runs only with DEMO_MODE=1. No production deployment.')
    init_db()
    from .management import init_management
    from .email_notifications import init_email
    with connect() as db:
        init_management(db,seed_demo=True)
        init_email(db)
    yield
app=FastAPI(title='LEI STYLE 報酬管理 検証版', version='3.5-email-management-demo', lifespan=lifespan)
app.mount('/assets',StaticFiles(directory=str(WEB)),name='assets')

@app.middleware('http')
async def response_protection(request:Request,call_next):
    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Frame-Options']='DENY'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Permissions-Policy']='camera=(), microphone=(), geolocation=()'
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control']='no-store'
    if request.url.path not in ('/docs','/redoc'):
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    return response


@app.get('/sw.js')
def service_worker(): return FileResponse(WEB/'sw.js',media_type='application/javascript',headers={'Cache-Control':'no-store','Service-Worker-Allowed':'/'})

class LoginIn(BaseModel): login: str; password: str
class CaseIn(BaseModel): period: str; business: str = '通信事業'
class WorkIn(BaseModel): work_date: str
class PerformanceIn(BaseModel): kind: str='成果'; result_ref: str; count: int=Field(ge=1,le=100000)
class ExpenseIn(BaseModel):
    travel_date: str; kind: str; origin: str; destination: str; purpose: str
    km: str='0'; amount_yen: int=Field(default=0,ge=0); toll_yen:int=Field(default=0,ge=0); parking_yen:int=Field(default=0,ge=0); evidence_id: str | None=None
class ReviewIn(BaseModel): confirmed_amount_yen: int; source_ref: str
class ApprovalIn(BaseModel): revision: int; calc_hash: str
class ReturnIn(BaseModel): reason: str
class ScheduleIn(BaseModel): scheduled_date: str
class PaymentIn(BaseModel): event_type:str='transfer'; amount_yen:int=Field(ge=0); paid_on:str; reference:str
class ReceiptIn(BaseModel): received_yen:int=Field(ge=0); received_on:str
class RateIn(BaseModel): user_id:str; business:str='通信事業'; day_rate:int=Field(ge=0); performance_unit_yen:int=Field(ge=0); tier_threshold:int|None=None; tier_day_rate:int|None=None; car_rate_yen_km:str='15'; effective_from:str
class DueIn(BaseModel): due_on: str; policy_reference: str; reason: str='契約条件の登録'

@app.get('/')
def homepage(): return FileResponse(WEB/'index.html',headers={'Cache-Control':'no-store'})

@app.get('/health')
def health(): return {'ok':True,'mode':'isolated-demo','bank_integration':False,'growthup_live':False,'google_sheets_live':False,'numbers_csv_import':True,'independent_reconciliation':True,'push_delivery':False,'email_delivery':False,'email_notifications':'dry_run_only','management_dashboard':True}

def bad(status,detail): raise HTTPException(status_code=status,detail=detail)

def user_from_request(req:Request, require_csrf:bool=False):
    token=req.cookies.get('le_session')
    if not token: bad(401,'ログインが必要です')
    sh=hashlib.sha256(token.encode()).hexdigest()
    with connect() as db:
        rec=db.execute('SELECT s.csrf,s.expires_at,u.* FROM sessions s JOIN users u ON s.user_id=u.id WHERE s.token_hash=?',(sh,)).fetchone()
    if not rec or not rec['active'] or rec['expires_at'] < now(): bad(401,'ログインし直してください')
    if require_csrf:
        if not secrets.compare_digest(req.headers.get('x-csrf-token',''),rec['csrf']): bad(403,'CSRFトークンが無効です')
        origin=req.headers.get('origin')
        if origin:
            base_origin=f'{req.url.scheme}://{req.url.netloc}'
            if origin != base_origin: bad(403,'不正な送信元です')
    user=dict(rec)
    # Management viewers stay in the administrator category but have no financial API access.
    from .management import get_access
    with connect() as db:
        access=get_access(db,user) if user['role']=='admin' else None
    user['observer_only']=bool(access and access['read_only'])
    user['management_scope']=access
    if user['observer_only']:
        allowed={('GET','/api/session'),('POST','/api/logout'),
                 ('GET','/api/management/summary'),('GET','/api/me/email'),('POST','/api/me/email'),
                 ('DELETE','/api/me/email'),('POST','/api/me/email/verify'),('GET','/api/me/email/preview')}
        if (req.method,req.url.path) not in allowed:
            bad(403,'このアカウントは管理状況の閲覧専用です')
    return user

def auth(req:Request): return user_from_request(req,False)
def auth_write(req:Request): return user_from_request(req,True)
def admin(u):
    if u['role']!='admin' or u.get('observer_only'): bad(403,'操作可能な管理者権限が必要です')
def owner(u):
    admin(u)
    if not u['owner_flag']: bad(403,'社長の承認権限が必要です')

def valid_date(s):
    try: return date.fromisoformat(s)
    except ValueError: bad(422,'日付はYYYY-MM-DDで入力してください')

def valid_period(s):
    if not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])',s): bad(422,'対象月が不正です')

def get_case(db, cid, u, manage=False):
    c=db.execute('SELECT * FROM cases WHERE id=?',(cid,)).fetchone()
    if not c: bad(404,'案件がありません')
    if c['user_id']!=u['id'] and (u['role']!='admin' or not manage): bad(404,'案件がありません')
    return c

def current_rate(db,c):
    # Use rules effective before the period end. Demo has one rule per staff.
    y,m=map(int,c['period'].split('-'))
    end=f'{y:04d}-{m:02d}-{monthrange(y,m)[1]:02d}'
    rate=db.execute('SELECT * FROM rate_rules WHERE user_id=? AND business=? AND effective_from<=? AND (effective_to IS NULL OR effective_to>=?) ORDER BY effective_from DESC,version DESC LIMIT 1',
        (c['user_id'],c['business'],end,c['period']+'-01')).fetchone()
    if not rate: bad(409,'対象の報酬マスタが未登録です')
    return dict(rate)

def rate_on_date(db,c,travel_date):
    r=db.execute('SELECT * FROM rate_rules WHERE user_id=? AND business=? AND effective_from<=? AND (effective_to IS NULL OR effective_to>=?) ORDER BY effective_from DESC,version DESC LIMIT 1',
       (c['user_id'],c['business'],travel_date,travel_date)).fetchone()
    if not r:bad(409,'移動日の燃料費単価マスタがありません')
    return dict(r)

def case_payload(db,c):
    days=[dict(r) for r in db.execute('SELECT * FROM workdays WHERE case_id=? ORDER BY work_date',(c['id'],))]
    perf=[dict(r) for r in db.execute('SELECT * FROM performances WHERE case_id=? ORDER BY rowid',(c['id'],))]
    exp=[dict(r) for r in db.execute('SELECT * FROM expenses WHERE case_id=? ORDER BY travel_date',(c['id'],))]
    pay=[dict(r) for r in db.execute('SELECT * FROM payment_events WHERE case_id=? ORDER BY created_at,id',(c['id'],))]
    receipts=[dict(r) for r in db.execute('SELECT * FROM receipts WHERE case_id=? ORDER BY created_at,id',(c['id'],))]
    ds=[dict(r) for r in db.execute('SELECT * FROM disputes WHERE case_id=? ORDER BY created_at',(c['id'],))]
    checks=[dict(r) for r in db.execute('SELECT id,revision,calc_hash,source_id,source_type,discrepancy_json,matches,imported_at FROM external_checks WHERE case_id=? ORDER BY imported_at,id',(c['id'],))]
    due=db.execute('SELECT due_on,policy_reference,set_at FROM payment_due_dates WHERE case_id=?',(c['id'],)).fetchone()
    pay_total=sum(p['amount_yen'] * (-1 if p['event_type'] in ('refund','reversal') else 1) for p in pay if p['event_type']!='failed')
    return {'case':dict(c),'workdays':days,'performances':perf,'expenses':exp,'payments':pay,'payment_total_yen':pay_total,'receipts':receipts,'disputes':ds,'independent_checks':checks,'contract_due_date':dict(due) if due else None,'statement':json.loads(c['statement_json']) if c['statement_json'] else None}

def touch(db,c,actor,reason):
    if c['status'] not in ('draft','returned','submitted','reviewing','needs_reconciliation','staff_pending','owner_pending'):
        bad(409,'確定後の修正は管理者の訂正工程で対応してください')
    db.execute("UPDATE cases SET status='draft',revision=revision+1,statement_json=NULL,calc_hash=NULL,planned_net_yen=NULL,reconciliation_status='unverified',reconciliation_source=NULL,accounting_accepted_at=NULL,staff_approved_revision=NULL,owner_approved_revision=NULL,updated_at=? WHERE id=?",(now(),c['id']))
    audit(db,actor,c['id'],reason,{'old_revision':c['revision']})

def note(db,uid,cid,kind,title,description,when):
    nid=secrets.token_hex(12)
    cur=db.execute('INSERT OR IGNORE INTO notifications(id,user_id,case_id,kind,title,detail,channel,local_date,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
        (nid,uid,cid,kind,title,description,'in_app',when,now()))
    if cur.rowcount:
        outbox(db,'notification_pending',{'user_id':uid,'case_id':cid,'kind':kind,'channels':['email','push'],'delivery':'not_configured'})

@app.post('/api/login')
def login(req:Request,p:LoginIn):
    with connect() as db:
        u=db.execute('SELECT * FROM users WHERE login=? AND active=1',(p.login,)).fetchone()
        if not u or not verify_password(p.password,u['password_hash']): bad(401,'アカウントまたはパスワードが違います')
        token=secrets.token_urlsafe(36); csrf=secrets.token_urlsafe(24)
        expires=(datetime.now(timezone.utc)+timedelta(hours=8)).isoformat(timespec='seconds')
        db.execute('INSERT INTO sessions VALUES(?,?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),u['id'],csrf,expires))
        audit(db,u['id'],None,'login')
    from .management import get_access
    with connect() as db:
        access=get_access(db,dict(u)) if u['role']=='admin' else None
    r=JSONResponse({'user':{'id':u['id'],'name':u['full_name'],'role':u['role'],'owner':bool(u['owner_flag']),
                          'observer_only':bool(access and access['read_only']),'management_scope':access},'csrf':csrf,'demo':True})
    r.set_cookie('le_session',token,httponly=True,secure=req.url.scheme=='https',samesite='lax',max_age=8*3600)
    return r

@app.get('/api/session')
def session(req:Request):
    u=auth(req); return {'user':{'id':u['id'],'name':u['full_name'],'role':u['role'],'owner':bool(u['owner_flag']),
                              'observer_only':u['observer_only'],'management_scope':u['management_scope']},'csrf':u['csrf'],'demo':True}

@app.post('/api/logout')
def logout(req:Request,u=Depends(auth_write)):
    with connect() as db: db.execute('DELETE FROM sessions WHERE token_hash=?',(hashlib.sha256(req.cookies['le_session'].encode()).hexdigest(),))
    r=JSONResponse({'ok':True});r.delete_cookie('le_session');return r

@app.get('/api/meta')
def meta(u=Depends(auth)):
    with connect() as db:
        rates=[dict(r) for r in db.execute('SELECT user_id,business,day_rate,performance_unit_yen,tier_threshold,tier_day_rate,car_rate_yen_km,version FROM rate_rules WHERE user_id=? ORDER BY version DESC',(u['id'],))]
        users=[dict(r) for r in db.execute('SELECT id,full_name,role,owner_flag FROM users ORDER BY full_name')] if u['role']=='admin' else []
    return {'rates':rates,'users':users,'features':{'growthup':'fixture_only','google_sheets':'four_readonly_csv_views' ,'email':'queued_not_sent','push':'service_worker_only','bank':'external_manual','tax':'demo_only'}}

@app.get('/api/cases')
def list_cases(period:str|None=None,u=Depends(auth)):
    with connect() as db:
        sql='SELECT c.*,u.full_name FROM cases c JOIN users u ON u.id=c.user_id'; where=[];args=[]
        if u['role']=='staff':where.append('c.user_id=?');args.append(u['id'])
        if period:valid_period(period);where.append('c.period=?');args.append(period)
        if where: sql+=' WHERE '+' AND '.join(where)
        sql+=' ORDER BY c.period DESC,c.created_at DESC'
        return {'cases':[dict(r) for r in db.execute(sql,args)]}

@app.post('/api/cases')
def open_case(p:CaseIn,u=Depends(auth_write)):
    valid_period(p.period)
    if not p.business or len(p.business)>60:bad(422,'事業名が不正です')
    cid=secrets.token_hex(12)
    with connect() as db:
        rate=db.execute('SELECT id FROM rate_rules WHERE user_id=? AND business=?',(u['id'],p.business)).fetchone()
        if not rate:bad(409,'対象事業の報酬マスタを登録してください')
        db.execute('INSERT OR IGNORE INTO cases(id,user_id,business,period,created_at,updated_at) VALUES(?,?,?,?,?,?)',(cid,u['id'],p.business,p.period,now(),now()))
        c=db.execute('SELECT * FROM cases WHERE user_id=? AND business=? AND period=?',(u['id'],p.business,p.period)).fetchone()
        if c['id']==cid:audit(db,u['id'],cid,'case_created')
    return {'id':c['id'],'created':c['id']==cid}

@app.get('/api/cases/{cid}')
def detail(cid:str,u=Depends(auth)):
    with connect() as db:
        c=get_case(db,cid,u,True)
        return case_payload(db,c)

@app.post('/api/cases/{cid}/workdays')
def workday_add(cid:str,p:WorkIn,u=Depends(auth_write)):
    d=valid_date(p.work_date)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u)
        if not p.work_date.startswith(c['period']):bad(422,'対象月の稼働日を指定してください')
        if db.execute('SELECT 1 FROM workdays WHERE case_id=? AND work_date=?',(cid,p.work_date)).fetchone():bad(409,'この日は登録済みです')
        db.execute('INSERT INTO workdays VALUES(?,?,?,?)',(secrets.token_hex(12),cid,p.work_date,'manual'))
        touch(db,c,u['id'],'workday_added')
    return {'ok':True}

@app.delete('/api/cases/{cid}/workdays/{work_date}')
def workday_delete(cid:str,work_date:str,u=Depends(auth_write)):
    valid_date(work_date)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u)
        x=db.execute('DELETE FROM workdays WHERE case_id=? AND work_date=?',(cid,work_date))
        if not x.rowcount:bad(404,'稼働日がありません')
        touch(db,c,u['id'],'workday_removed')
    return {'ok':True}

@app.post('/api/cases/{cid}/growthup-demo-import')
def growthup_import(cid:str,u=Depends(auth_write)):
    # Explicit simulation; never claim that Growth UP is connected.
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u)
        added=0
        for day in [3,7,12,17]:
            s=f'{c["period"]}-{day:02d}'
            if not db.execute('SELECT 1 FROM workdays WHERE case_id=? AND work_date=?',(cid,s)).fetchone():
                db.execute('INSERT INTO workdays VALUES(?,?,?,?)',(secrets.token_hex(12),cid,s,'growthup_fixture'))
                added+=1
        if added:touch(db,c,u['id'],'growthup_fixture_imported')
    return {'demo_only':True,'added':added,'source':'bundled synthetic sample, NOT Growth UP API'}

@app.post('/api/cases/{cid}/performances')
def performance_add(cid:str,p:PerformanceIn,u=Depends(auth_write)):
    if not p.result_ref.strip() or len(p.result_ref)>80:bad(422,'実績IDが必要です')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u)
        try:db.execute('INSERT INTO performances VALUES(?,?,?,?,?,0)',(secrets.token_hex(12),cid,p.kind,p.result_ref,p.count))
        except Exception as e:
            if 'UNIQUE' in str(e):bad(409,'実績IDが重複しています')
            raise
        touch(db,c,u['id'],'performance_submitted')
    return {'ok':True,'status':'pending_verification'}

@app.post('/api/cases/{cid}/expenses')
def expense_add(cid:str,p:ExpenseIn,u=Depends(auth_write)):
    valid_date(p.travel_date)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u)
        if not p.travel_date.startswith(c['period']):bad(422,'対象月の交通費を指定してください')
        if not p.origin.strip() or not p.destination.strip() or not p.purpose.strip():bad(422,'区間・用途を入力してください')
        evidence=db.execute('SELECT id FROM evidences WHERE id=? AND owner_id=?',(p.evidence_id,u['id'])).fetchone() if p.evidence_id else None
        if not evidence:bad(422,'写真またはPDFの証憑を添付してください')
        rate=rate_on_date(db,c,p.travel_date)
        if p.kind=='car':rate_yen=rate['car_rate_yen_km']
        else:rate_yen='0'
        try:total=expense_amount(p.kind,p.km,rate_yen,p.amount_yen,p.toll_yen,p.parking_yen)
        except (ValueError,ArithmeticError) as e:bad(422,str(e))
        if total<0 or total>500000:bad(422,'交通費の金額を確認してください')
        db.execute('INSERT INTO expenses VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(
            secrets.token_hex(12),cid,p.travel_date,p.kind,p.origin,p.destination,p.purpose,p.km,rate_yen,p.amount_yen,p.toll_yen,p.parking_yen,total,0,p.evidence_id,now()))
        touch(db,c,u['id'],'expense_submitted')
    return {'ok':True,'calculated_yen':total,'pending_review':True}

@app.post('/api/evidence')
async def evidence_upload(case_id:str=Form(...),file:UploadFile=File(...),u=Depends(auth_write)):
    with connect() as db:get_case(db,case_id,u)
    content=await file.read(5*1024*1024+1)
    if not content or len(content)>5*1024*1024:bad(413,'最大5MBのファイルを指定してください')
    mime=(file.content_type or '').lower()
    valid = (mime=='application/pdf' and content[:5]==b'%PDF-') or \
        (mime=='image/png' and content[:8]==b'\x89PNG\r\n\x1a\n') or \
        (mime=='image/jpeg' and content[:3]==b'\xff\xd8\xff') or \
        (mime in ('image/heic','image/heif') and content[4:8]==b'ftyp')
    if not valid:bad(415,'JPEG・PNG・HEIC・PDFの正しいファイルだけ登録できます')
    eid=secrets.token_hex(14)
    folder=store.DB_PATH.parent/'evidences'
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/(eid+'.bin');target.write_bytes(content)
    with connect() as db:
        db.execute('INSERT INTO evidences VALUES(?,?,?,?,?,?,?)',(eid,u['id'],str(target),Path(file.filename or 'file').name[:100],mime,hashlib.sha256(content).hexdigest(),now()))
        audit(db,u['id'],case_id,'evidence_added',{'id':eid,'type':mime})
    return {'id':eid,'filename':file.filename,'ok':True}

@app.get('/api/evidence/{eid}')
def evidence_get(eid:str,u=Depends(auth)):
    with connect() as db:
        e=db.execute('SELECT * FROM evidences WHERE id=?',(eid,)).fetchone()
        if not e or (e['owner_id']!=u['id'] and u['role']!='admin'):bad(404,'ファイルを表示できません')
        audit(db,u['id'],None,'evidence_viewed',{'id':eid})
        return FileResponse(e['object_path'],media_type=e['mime'],headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'none'; sandbox"})

def invalidate_calc(db,c,actor,reason):
    db.execute("UPDATE cases SET status='reviewing',revision=revision+1,statement_json=NULL,calc_hash=NULL,planned_net_yen=NULL,reconciliation_status='unverified',reconciliation_source=NULL,accounting_accepted_at=NULL,staff_approved_revision=NULL,owner_approved_revision=NULL,updated_at=? WHERE id=?",(now(),c['id']))
    audit(db,actor,c['id'],reason,{'revision_before':c['revision']})

@app.post('/api/admin/performances/{pid}/verify')
def verify_performance(pid:str,u=Depends(auth_write)):
    admin(u)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        p=db.execute('SELECT * FROM performances WHERE id=?',(pid,)).fetchone()
        if not p:bad(404,'実績がありません')
        c=get_case(db,p['case_id'],u,True)
        if c['status'] in ('confirmed','receipt_pending','complete','disputed'):bad(409,'確定済みの実績は直接変更できません')
        if not p['verified']:
            db.execute('UPDATE performances SET verified=1 WHERE id=?',(pid,))
            invalidate_calc(db,c,u['id'],'performance_verified')
    return {'ok':True}

@app.post('/api/admin/expenses/{eid}/approve')
def approve_expense(eid:str,u=Depends(auth_write)):
    admin(u)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        e=db.execute('SELECT * FROM expenses WHERE id=?',(eid,)).fetchone()
        if not e:bad(404,'交通費がありません')
        c=get_case(db,e['case_id'],u,True)
        if c['status'] in ('confirmed','receipt_pending','complete','disputed'):bad(409,'確定済みの経費は直接変更できません')
        if not e['evidence_id']:bad(409,'証拠ファイルを確認してください')
        if not e['approved']:
            db.execute('UPDATE expenses SET approved=1 WHERE id=?',(eid,))
            invalidate_calc(db,c,u['id'],'expense_approved')
    return {'ok':True}

@app.post('/api/cases/{cid}/submit')
def submit(cid:str,u=Depends(auth_write)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u)
        if c['status'] not in ('draft','returned'):bad(409,'すでに提出済みです')
        count=db.execute('SELECT COUNT(*) n FROM workdays WHERE case_id=?',(cid,)).fetchone()['n']
        if not count:bad(409,'稼働日を1日以上入力してください')
        db.execute("UPDATE cases SET status='submitted',updated_at=? WHERE id=?",(now(),cid))
        audit(db,u['id'],cid,'claim_submitted',{'workdays':count})
        for a in db.execute('SELECT id FROM users WHERE role="admin" AND active=1 AND id NOT IN (SELECT user_id FROM management_access WHERE read_only=1)'):
            note(db,a['id'],cid,'claim_submitted','報酬申請を受け付けました','管理画面で審査してください',date.today().isoformat())
    return {'ok':True,'status':'submitted'}

@app.post('/api/admin/cases/{cid}/calculate')
def admin_calculate(cid:str,u=Depends(auth_write)):
    admin(u)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u,True)
        if c['status'] not in ('submitted','reviewing','needs_reconciliation'):bad(409,'この状態では計算できません')
        w=[dict(r) for r in db.execute('SELECT * FROM workdays WHERE case_id=?',(cid,))]
        p=[dict(r) for r in db.execute('SELECT * FROM performances WHERE case_id=?',(cid,))]
        e=[dict(r) for r in db.execute('SELECT * FROM expenses WHERE case_id=?',(cid,))]
        if not w:bad(409,'稼働データがありません')
        if any(not r['verified'] for r in p):bad(409,'未照合の実績があります')
        if any(not r['approved'] for r in e):bad(409,'未承認の交通費があります')
        active=current_rate(db,c)
        rate_history=[dict(r) for r in db.execute('SELECT * FROM rate_rules WHERE user_id=? AND business=? ORDER BY effective_from,version',(c['user_id'],c['business']))]
        # No result/verification date exists yet; fail closed if performance rates changed within the same month.
        monthly_rules=[r for r in rate_history if r['effective_from']<=f'{c["period"]}-{monthrange(*map(int,c["period"].split("-")))[1]:02d}'
                       and (not r['effective_to'] or r['effective_to']>=c['period']+'-01')]
        if p and len({int(r['performance_unit_yen']) for r in monthly_rules})>1:
            bad(409,'成果単価が月途中で変更されました。成果の確定日データが未定義のため自動計算を保留します')
        try:s=calc_statement(w,p,e,active,rate_history)
        except ValueError as ex:bad(409,str(ex))
        db.execute('INSERT OR IGNORE INTO statement_snapshots(id,case_id,revision,calc_hash,statement_json,recorded_by,recorded_at) VALUES(?,?,?,?,?,?,?)',
            (secrets.token_hex(12),cid,c['revision'],s['calc_hash'],json.dumps(s,ensure_ascii=False),u['id'],now()))
        db.execute("UPDATE cases SET status='needs_reconciliation',statement_json=?,calc_hash=?,planned_net_yen=?,reconciliation_status='unverified',reconciliation_source=NULL,updated_at=? WHERE id=?",
                (json.dumps(s,ensure_ascii=False),s['calc_hash'],s['planned_net_yen'],now(),cid))
        audit(db,u['id'],cid,'calculation_completed',{'revision':c['revision'],'hash':s['calc_hash'][:12]})
    return {'statement':s,'status':'needs_reconciliation','warning':'税区分・源泉等はデモ仮定。正式運用不可'}

@app.post('/api/admin/cases/{cid}/accounting-accept')
def accounting_accept(cid:str,p:ReviewIn,u=Depends(auth_write)):
    admin(u)
    if len(p.source_ref.strip())<4:bad(422,'独立した照合資料の識別情報を入力してください')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u,True)
        if c['status']!='needs_reconciliation':bad(409,'まず計算・審査を完了してください')
        evidence=db.execute('SELECT * FROM external_checks WHERE case_id=? AND revision=? AND calc_hash=? AND source_id=? ORDER BY imported_at DESC LIMIT 1',
            (cid,c['revision'],c['calc_hash'],p.source_ref)).fetchone()
        if not evidence:
            bad(409,'独立したNumbers/経理CSVを先に取込み、照合結果を確認してください。手入力額だけでは独立照合になりません')
        if int(evidence['external_net_yen'])!=p.confirmed_amount_yen:
            bad(409,'経理受理金額はインポート済み独立CSVの金額と一致させてください')
        if not evidence['matches']:
            db.execute("UPDATE cases SET reconciliation_status='mismatch',reconciliation_source=?,updated_at=? WHERE id=?",(p.source_ref,now(),cid))
            audit(db,u['id'],cid,'reconciliation_mismatch',{'source':p.source_ref,'differences':evidence['discrepancy_json']})
            return {'ok':False,'mismatch':True,'difference_yen':p.confirmed_amount_yen-int(c['planned_net_yen']),
                    'differences':json.loads(evidence['discrepancy_json'])}
        db.execute("UPDATE cases SET status='staff_pending',reconciliation_status='matched',reconciliation_source=?,accounting_accepted_at=?,updated_at=? WHERE id=?",(p.source_ref,now(),now(),cid))
        audit(db,u['id'],cid,'accounting_accepted',{'source':p.source_ref})
        note(db,c['user_id'],cid,'staff_approval','報酬明細の確認をお願いします','マイページで計算内訳を確認し承認してください',date.today().isoformat())
    return {'ok':True,'status':'staff_pending'}

@app.post('/api/cases/{cid}/staff-approve')
def staff_approve(cid:str,p:ApprovalIn,u=Depends(auth_write)):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u)
        if c['status']!='staff_pending':bad(409,'現在、本人承認できない状態です')
        if p.revision!=c['revision'] or not secrets.compare_digest(p.calc_hash,c['calc_hash'] or ''):
            bad(409,'明細が更新されました。最新版を確認してください')
        db.execute("UPDATE cases SET status='owner_pending',staff_approved_revision=?,updated_at=? WHERE id=?",(c['revision'],now(),cid))
        audit(db,u['id'],cid,'staff_approved',{'revision':c['revision'],'hash':c['calc_hash'][:12]})
        for person in db.execute('SELECT id FROM users WHERE owner_flag=1 AND active=1 AND id NOT IN (SELECT user_id FROM management_access WHERE read_only=1)'):
            note(db,person['id'],cid,'owner_approval','社長承認が必要です','本人承認済みの明細を確認してください',date.today().isoformat())
    return {'ok':True,'status':'owner_pending'}

@app.post('/api/owner/cases/{cid}/approve')
def owner_approve(cid:str,p:ApprovalIn,u=Depends(auth_write)):
    owner(u)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u,True)
        if c['status']!='owner_pending' or c['staff_approved_revision']!=c['revision']:bad(409,'本人による同じ版の承認が必要です')
        if p.revision!=c['revision'] or not secrets.compare_digest(p.calc_hash,c['calc_hash'] or ''):bad(409,'明細版が一致しません')
        if c['reconciliation_status']!='matched' or not c['accounting_accepted_at']:bad(409,'経理受理と独立CSV照合が必要です')
        if c['user_id']==u['id']:bad(403,'本人と最終承認者は同じ人にはできません')
        policy=db.execute('SELECT status FROM policy_decisions WHERE user_id=? AND business=?',(c['user_id'],c['business'])).fetchone()
        if not policy or policy['status'] not in ('approved','demo_approved'):bad(409,'経理・税務ルールが未決です。確定できません')
        db.execute("UPDATE cases SET status='confirmed',owner_approved_revision=?,confirmed_at=?,updated_at=? WHERE id=?",(c['revision'],now(),now(),cid))
        audit(db,u['id'],cid,'owner_approved_and_confirmed',{'revision':c['revision'],'amount_yen':c['planned_net_yen']})
        note(db,c['user_id'],cid,'statement_confirmed','報酬明細が確定しました','確定したPDFをアプリで確認できます',date.today().isoformat())
    return {'ok':True,'status':'confirmed'}

@app.post('/api/admin/cases/{cid}/return')
def return_case(cid:str,p:ReturnIn,u=Depends(auth_write)):
    admin(u)
    if len(p.reason.strip())<3:bad(422,'差戻し理由を入力してください')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u,True)
        if c['status'] in ('receipt_pending','complete','disputed') or db.execute('SELECT 1 FROM payment_events WHERE case_id=?',(cid,)).fetchone():bad(409,'振込記録後は訂正専用フローが必要です')
        db.execute("UPDATE cases SET status='returned',revision=revision+1,statement_json=NULL,calc_hash=NULL,planned_net_yen=NULL,reconciliation_status='unverified',reconciliation_source=NULL,accounting_accepted_at=NULL,staff_approved_revision=NULL,owner_approved_revision=NULL,confirmed_at=NULL,updated_at=? WHERE id=?",(now(),cid))
        audit(db,u['id'],cid,'returned',{'reason':p.reason})
        note(db,c['user_id'],cid,'claim_returned','報酬申請の修正依頼',p.reason,date.today().isoformat())
    return {'ok':True,'status':'returned'}

@app.post('/api/admin/cases/{cid}/schedule')
def schedule_payment(cid:str,p:ScheduleIn,u=Depends(auth_write)):
    admin(u);valid_date(p.scheduled_date)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u,True)
        if c['status'] not in ('confirmed','receipt_pending','disputed','complete'):bad(409,'確定していない報酬です')
        db.execute('UPDATE cases SET scheduled_date=?,updated_at=? WHERE id=?',(p.scheduled_date,now(),cid))
        audit(db,u['id'],cid,'payment_date_set',{'date':p.scheduled_date})
        note(db,c['user_id'],cid,'payment_scheduled','振込予定日のお知らせ',p.scheduled_date,date.today().isoformat())
    return {'ok':True}

def pay_revision(db,cid):
    payments=[f'{r["id"]}:{r["event_type"]}:{r["amount_yen"]}' for r in db.execute('SELECT id,event_type,amount_yen FROM payment_events WHERE case_id=? ORDER BY created_at,id',(cid,))]
    return hashlib.sha256('|'.join(payments).encode()).hexdigest()

@app.post('/api/admin/cases/{cid}/payments')
def record_payment(cid:str,p:PaymentIn,u=Depends(auth_write)):
    admin(u);valid_date(p.paid_on)
    if p.event_type not in ('transfer','additional','refund','reversal','failed'):bad(422,'振込イベントの種別が不正です')
    if not p.reference.strip():bad(422,'振込管理番号・証跡を記録してください')
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u,True)
        if c['status'] not in ('confirmed','receipt_pending','disputed','complete'):bad(409,'報酬が確定していません')
        if db.execute('SELECT 1 FROM payment_events WHERE case_id=? AND reference=?',(cid,p.reference)).fetchone():bad(409,'同じ振込管理番号は登録済みです')
        db.execute('INSERT INTO payment_events VALUES(?,?,?,?,?,?,?,?)',(secrets.token_hex(12),cid,p.event_type,p.amount_yen,p.paid_on,p.reference,u['id'],now()))
        if p.event_type!='failed':
            db.execute("UPDATE cases SET status='receipt_pending',updated_at=? WHERE id=?",(now(),cid))
            note(db,c['user_id'],cid,'receipt_confirmation','入金額をご確認ください','実際に着金した金額を確認して報告してください',date.today().isoformat())
        audit(db,u['id'],cid,'payment_event_recorded',{'type':p.event_type,'reference':p.reference})
    return {'ok':True,'status':'receipt_pending' if p.event_type!='failed' else c['status']}

@app.post('/api/cases/{cid}/receipt')
def confirm_receipt(cid:str,p:ReceiptIn,u=Depends(auth_write)):
    valid_date(p.received_on)
    with connect() as db:
        db.execute('BEGIN IMMEDIATE');c=get_case(db,cid,u)
        if c['status']!='receipt_pending':bad(409,'会社側の振込記録後に入金確認できます')
        pay=[dict(x) for x in db.execute('SELECT * FROM payment_events WHERE case_id=?',(cid,))]
        total=sum(e['amount_yen']*(-1 if e['event_type'] in ('refund','reversal') else 1) for e in pay if e['event_type']!='failed')
        match=(total==int(c['planned_net_yen'])==p.received_yen)
        db.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?,?,?)',(secrets.token_hex(12),cid,u['id'],p.received_yen,p.received_on,pay_revision(db,cid),int(match),now()))
        db.execute('UPDATE cases SET status=?,updated_at=? WHERE id=?',('complete' if match else 'disputed',now(),cid))
        if not match:
            db.execute('INSERT INTO disputes VALUES(?,?,?,?,?,?,?)',(secrets.token_hex(12),cid,u['id'],f'入金差異：受領額 {p.received_yen} 円。会社振込記録 {total} 円。','open',now(),None))
        audit(db,u['id'],cid,'receipt_confirmed' if match else 'receipt_disputed',{'matches':match})
    return {'ok':match,'status':'complete' if match else 'disputed','company_recorded_yen':total}

@app.get('/api/notifications')
def get_notifications(u=Depends(auth)):
    with connect() as db:
        return {'notifications':[dict(r) for r in db.execute('SELECT id,kind,title,detail,created_at,read_at,case_id FROM notifications WHERE user_id=? ORDER BY created_at DESC LIMIT 100',(u['id'],))]}

@app.post('/api/admin/reminders/run')
def run_reminders(on:str,u=Depends(auth_write)):
    admin(u)
    day=valid_date(on)
    candidates=[(day.year,day.month)]
    if day.day<=3:
        prev=day.replace(day=1)-timedelta(days=1)
        candidates.append((prev.year,prev.month))
    periods=[f'{y:04d}-{m:02d}' for y,m in candidates if day in reminder_days(y,m)]
    created=0
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        owner_row=db.execute('SELECT id FROM users WHERE owner_flag=1 AND active=1 AND id NOT IN (SELECT user_id FROM management_access WHERE read_only=1) LIMIT 1').fetchone()
        admin_row=db.execute("SELECT id FROM users WHERE role='admin' AND owner_flag=0 AND active=1 AND id NOT IN (SELECT user_id FROM management_access WHERE read_only=1) LIMIT 1").fetchone()
        # Digest administrative steps to one reminder per person, period and day.
        for period in periods:
            queue={}
            for staff in db.execute("SELECT * FROM users WHERE role='staff' AND active=1"):
                cases=db.execute('SELECT * FROM cases WHERE user_id=? AND period=?',(staff['id'],period)).fetchall()
                if not cases:
                    key=(staff['id'],'missing_'+staff['id']+'_'+period,'claim_missing')
                    queue.setdefault(key,[]).append(staff['full_name'])
                for c in cases:
                    paid=bool(db.execute("SELECT 1 FROM payment_events WHERE case_id=? AND event_type!='failed'",(c['id'],)).fetchone())
                    stage=reminder_stage(dict(c),paid)
                    if not stage or stage=='receipt_confirmation': continue
                    if stage=='owner_approval':
                        target=owner_row['id'] if owner_row else None
                    elif stage=='admin_review':
                        target=admin_row['id'] if admin_row else owner_row['id'] if owner_row else None
                    else:
                        target=staff['id']
                    if not target:continue
                    key_id=f'digest:{period}:{stage}' if stage in ('owner_approval','admin_review') else c['id']
                    queue.setdefault((target,key_id,stage),[]).append(f'{staff["full_name"]} / {c["business"]}')
            for (target,case_ref,stage),names in queue.items():
                if db.execute('SELECT 1 FROM notifications WHERE user_id=? AND case_id=? AND kind=? AND local_date=? AND channel=?',
                              (target,case_ref,stage,on,'in_app')).fetchone():continue
                brief='、'.join(names[:5])+(' ほか' if len(names)>5 else '')
                note(db,target,case_ref,stage,'報酬処理の未完了通知',f'{period}／{stage}：{len(names)}件。{brief}',on)
                created+=1
        audit(db,u['id'],None,'reminder_batch_run',{'on':on,'created':created,'periods':periods})
    return {'created':created,'periods':periods,'channels':'in_app only; external email/push queued, not sent'}

@app.post('/api/admin/due-alerts/run')
def run_due_alerts(on:str,u=Depends(auth_write)):
    admin(u);day=valid_date(on)
    created=0
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        target=db.execute('SELECT id FROM users WHERE owner_flag=1 AND active=1 AND id NOT IN (SELECT user_id FROM management_access WHERE read_only=1) LIMIT 1').fetchone()
        if not target:return {'created':0,'warning':'owner missing'}
        for c in db.execute("SELECT c.*,d.due_on FROM cases c JOIN payment_due_dates d ON d.case_id=c.id WHERE c.status!='complete'"):
            days=(date.fromisoformat(c['due_on'])-day).days
            if days not in (5,3,1,0) and not (days<0 and days%3==0):continue
            kind='payment_due_overdue' if days<0 else 'payment_due_alert'
            if db.execute('SELECT 1 FROM notifications WHERE user_id=? AND case_id=? AND kind=? AND local_date=? AND channel=?',
                          (target['id'],c['id'],kind,on,'in_app')).fetchone():continue
            title='支払期日を超過しています' if days<0 else '契約上の支払期限が近づいています'
            note(db,target['id'],c['id'],kind,title,f'{c["period"]} {c["business"]}：期日 {c["due_on"]}／状態 {c["status"]}',on)
            created+=1
        audit(db,u['id'],None,'due_alert_run',{'on':on,'created':created})
    return {'created':created,'as_of':on,'channels':'in_app only; external delivery unconfigured'}

@app.get('/api/admin/audit')
def audit_list(u=Depends(auth)):
    admin(u)
    with connect() as db:
        return {'audits':[dict(r) for r in db.execute('SELECT user_id,case_id,action,detail_json,created_at FROM audits ORDER BY created_at DESC LIMIT 200')]}

@app.get('/api/admin/outbox')
def outbox_list(u=Depends(auth)):
    admin(u)
    with connect() as db:
        a=[dict(r) for r in db.execute('SELECT id,event_type,payload_json,status,created_at FROM outbox ORDER BY created_at DESC LIMIT 70')]
        return {'outbox':a,'notice':'External email, push and Google Sheets connections are NOT active.'}

@app.get('/api/admin/rates')
def list_rates(u=Depends(auth)):
    admin(u)
    with connect() as db:
        return {'rules':[dict(x) for x in db.execute('SELECT * FROM rate_rules ORDER BY user_id,business,version DESC')]}

@app.post('/api/admin/rates')
def update_rates(p:RateIn,u=Depends(auth_write)):
    admin(u)
    bad(409,'Ver.3.3では単価の即時変更を禁止。/api/admin/rates/proposals で申請し別人の承認を得てください')

def _make_pdf(c, staff_name, row_data):
    pdfmetrics.registerFont(UnicodeCIDFont('HeiseiKakuGo-W5'))
    stream=io.BytesIO(); pdf=canvas.Canvas(stream,pagesize=(595,842))
    pdf.setTitle('LEI STYLE - 報酬明細（検証版）')
    pdf.setFont('HeiseiKakuGo-W5',21)
    pdf.drawString(43,785,'LEI STYLE｜報酬明細')
    pdf.setFont('HeiseiKakuGo-W5',12)
    pdf.drawString(43,747,f'氏名：{staff_name}　対象月：{c["period"]}')
    pdf.drawString(43,716,f'事業：{c["business"]}　状態：{c["status"]}')
    data=json.loads(c['statement_json']) if c['statement_json'] else {}
    labels=[('稼働日数',str(data.get('workdays','-'))+' 日'),('適用日当',f'{data.get("rate_yen",0):,} 円'),
        ('基本報酬',f'{data.get("base_yen",0):,} 円'),('確定成果件数',str(data.get('verified_results','-'))),
        ('成果報酬',f'{data.get("performance_yen",0):,} 円'),('承認済み交通費',f'{data.get("approved_expenses_yen",0):,} 円'),
        ('試算合計',f'{data.get("planned_net_yen",0):,} 円')]
    y=668; pdf.setFont('HeiseiKakuGo-W5',14)
    for label,value in labels:
        pdf.drawString(52,y,label); pdf.drawRightString(542,y,value);pdf.line(52,y-9,543,y-9);y-=56
    pdf.setFont('HeiseiKakuGo-W5',11)
    pdf.drawString(52,210,f'計算版：{c["revision"]}　照合：{c["reconciliation_status"]}')
    pdf.drawString(52,179,'【DEMO】架空データ・税金/源泉ルール未確定。正式な支払書類ではありません。')
    pdf.drawString(52,158,'銀行振込はアプリでは実行していません。')
    pdf.save();return stream.getvalue()

@app.get('/api/cases/{cid}/statement.pdf')
def statement_pdf(cid:str,u=Depends(auth)):
    with connect() as db:
        c=get_case(db,cid,u,True)
        if not c['statement_json']:bad(404,'まだ明細が作成されていません')
        who=db.execute('SELECT full_name FROM users WHERE id=?',(c['user_id'],)).fetchone()['full_name']
        data=_make_pdf(c,who,case_payload(db,c))
        audit(db,u['id'],cid,'statement_downloaded')
    return Response(data,media_type='application/pdf',headers={'Content-Disposition':f'inline; filename="statement-{c["period"]}.pdf"','Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})

def _csv_safe(s):
    s=str(s) if s is not None else ''
    return "'"+s if s.lstrip().startswith(('=','+','-','@','\t','\r')) else s

def _rows_csv(rows):
    buffer=io.StringIO();writer=csv.writer(buffer)
    writer.writerow(['対象月','事業','申請状況','自動計算額(円)','振込記録合計(円)','受領額(円)','本人承認版','社長承認版','経理受理日時','支払予定日'])
    for x in rows:
        c=x['case']
        writer.writerow([_csv_safe(c['period']),_csv_safe(c['business']),_csv_safe(c['status']),c['planned_net_yen'] or '',x['payment_total_yen'], x['receipts'][-1]['received_yen'] if x['receipts'] else '',c['staff_approved_revision'] or '',c['owner_approved_revision'] or '',_csv_safe(c['accounting_accepted_at'] or ''),_csv_safe(c['scheduled_date'] or '')])
    return '\ufeff'+buffer.getvalue()

@app.get('/api/archive')
def archive(year:int=2026,format:str='json',u=Depends(auth)):
    if year<2020 or year>2100:bad(422,'対象年を確認してください')
    with connect() as db:
        if u['role']=='admin':
            rows=db.execute('SELECT c.*,u.full_name FROM cases c JOIN users u ON u.id=c.user_id WHERE c.period LIKE ? ORDER BY c.period,c.user_id',(f'{year}-%',)).fetchall()
        else:
            rows=db.execute('SELECT c.*,u.full_name FROM cases c JOIN users u ON u.id=c.user_id WHERE c.period LIKE ? AND c.user_id=? ORDER BY c.period',(f'{year}-%',u['id'])).fetchall()
        reports=[case_payload(db,c) for c in rows]
        if format=='json':return {'year':year,'cases':reports,'scope':'admin_all' if u['role']=='admin' else 'self_only'}
        csv_data=_rows_csv(reports)
        if format=='csv':return Response(csv_data,media_type='text/csv; charset=utf-8',headers={'Content-Disposition':f'attachment; filename="year-{year}.csv"','Cache-Control':'no-store'})
        if format=='zip':
            stream=io.BytesIO()
            with zipfile.ZipFile(stream,'w',zipfile.ZIP_DEFLATED) as z:
                z.writestr(f'year-{year}.csv',csv_data)
                for c in rows:
                    if not c['statement_json']:continue
                    z.writestr(f'{c["period"]}-{c["user_id"]}.pdf',_make_pdf(c,c['full_name'],None))
            return Response(stream.getvalue(),media_type='application/zip',headers={'Content-Disposition':f'attachment; filename="year-{year}.zip"','Cache-Control':'no-store'})
        if format=='pdf':
            pdfmetrics.registerFont(UnicodeCIDFont('HeiseiKakuGo-W5'))
            stream=io.BytesIO();pdf=canvas.Canvas(stream,pagesize=(595,842));pdf.setFont('HeiseiKakuGo-W5',18)
            pdf.drawString(42,785,f'LEI STYLE｜{year}年 報酬管理一覧（検証版）')
            y=741;pdf.setFont('HeiseiKakuGo-W5',10)
            for x in reports:
                c=x['case'];line=f'{c["period"]}  {c["business"]}  {c["status"]}  {c["planned_net_yen"] if c["planned_net_yen"] is not None else "未確定"} 円'
                pdf.drawString(45,y,line);y-=31
                if y<75:pdf.showPage();pdf.setFont('HeiseiKakuGo-W5',10);y=780
            pdf.drawString(45,y-35,'【DEMO】税務申告用の正式資料ではありません。');pdf.save()
            return Response(stream.getvalue(),media_type='application/pdf',headers={'Content-Disposition':f'attachment; filename="year-{year}.pdf"','Cache-Control':'no-store'})
    bad(422,'format は json/csv/zip/pdf を指定してください')

@app.get('/api/admin/ledger.csv')
def ledger_export(u=Depends(auth)):
    admin(u)
    with connect() as db:
        rows=db.execute('SELECT * FROM cases ORDER BY period,user_id').fetchall()
        reports=[case_payload(db,c) for c in rows]
    return Response(_rows_csv(reports),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="sheets-import-ledger.csv"','Cache-Control':'no-store'})

@app.get('/api/admin/dashboard')
def dashboard(u=Depends(auth)):
    admin(u)
    with connect() as db:
        rows=[dict(x) for x in db.execute('SELECT c.*,u.full_name FROM cases c JOIN users u ON u.id=c.user_id ORDER BY c.period DESC,u.full_name')]
        count={}
        for c in rows:count[c['status']]=count.get(c['status'],0)+1
        return {'total':len(rows),'counts':count,'cases':rows,'external_integrations':'Not yet configured'}

# AIBL Ver.3.3 risk-driven extensions. Imported last, after access-control helpers.
from .aibl33_routes import register_routes
register_routes(app)
from .management_routes import register_management_routes
register_management_routes(app)
