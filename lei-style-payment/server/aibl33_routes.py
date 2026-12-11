"""AIBL V3.3 risk-driven prototype extensions: CSV provenance, change control, due dates, Sheets views."""
from __future__ import annotations
import csv
import hashlib
import io
import json
import secrets
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from fastapi import UploadFile, File, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field
from .external_csv import FIELDS, parse_independent_csv, differences, ExternalCsvError
from . import db as store


class RateProposalIn(BaseModel):
    user_id: str
    business: str='通信事業'
    day_rate: int=Field(ge=0)
    performance_unit_yen: int=Field(ge=0)
    tier_threshold: int|None=None
    tier_day_rate: int|None=None
    car_rate_yen_km: str='15'
    effective_from: str

class DueInput(BaseModel):
    due_on: str
    policy_reference: str
    reason: str='契約条件の登録'


def register_routes(app):
    # Called after main.py has registered its existing endpoints.
    from . import main as m

    @app.get('/api/admin/reconciliation/template.csv')
    def external_template(u=Depends(m.auth)):
        m.admin(u)
        text='\ufeff'+','.join(FIELDS)+'\r\n'
        return Response(text,media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition':'attachment; filename="numbers-independent-template.csv"','Cache-Control':'no-store'})

    @app.post('/api/admin/reconciliation/import-csv')
    async def import_external(file:UploadFile=File(...),u=Depends(m.auth_write)):
        m.admin(u)
        raw=await file.read(512*1024+1)
        try:
            records=parse_independent_csv(raw)
        except ExternalCsvError as ex:
            m.bad(422,str(ex))
        source_id='NUMBERS_CSV_'+hashlib.sha256(raw).hexdigest()[:24]
        validated=[]
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            # Validate all rows before writing a single row: file import is atomic.
            for pos,record in enumerate(records,2):
                case=db.execute('SELECT * FROM cases WHERE user_id=? AND period=? AND business=?',
                    (record['staff_id'],record['period'],record['business'])).fetchone()
                if not case or not case['statement_json'] or case['status']!='needs_reconciliation':
                    m.bad(409,f'{pos}行目: 対象案件の計算が未完了か、すでに照合済みです')
                statement=json.loads(case['statement_json'])
                diff=differences(statement,record)
                validated.append((case,record,diff))
            inserted=0
            for case,record,diff in validated:
                cursor=db.execute('INSERT OR IGNORE INTO external_checks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(
                    secrets.token_hex(12),case['id'],case['revision'],case['calc_hash'],source_id,
                    'numbers_csv',record['workdays'],record['verified_results'],
                    record['approved_expenses_yen'],record['planned_net_yen'],
                    json.dumps(diff,ensure_ascii=False,sort_keys=True),int(not bool(diff)),u['id'],store.now()))
                inserted+=cursor.rowcount
                m.audit(db,u['id'],case['id'],'independent_csv_comparison',{
                    'source_id':source_id,'revision':case['revision'],'matches':not bool(diff),'fields':list(diff)})
            m.audit(db,u['id'],None,'numbers_csv_batch_imported',{'source':source_id,'inserted':inserted,'rows':len(records)})
        return {'ok':True,'source_ref':source_id,'rows':len(records),'inserted':inserted,
                'results':[{'case_id':c['id'],'revision':c['revision'],'source_ref':source_id,
                  'matched':not bool(d),'differences':d} for c,_,d in validated],
                'notice':'CSVは経理の独立した正本から出力してください。CSVの出所の正当性はシステムだけでは証明できません。'}

    @app.get('/api/admin/reconciliation/{cid}')
    def list_independent(cid:str,u=Depends(m.auth)):
        m.admin(u)
        with store.connect() as db:
            c=m.get_case(db,cid,u,True)
            rows=[dict(x) for x in db.execute('SELECT * FROM external_checks WHERE case_id=? ORDER BY imported_at DESC,id DESC',(cid,))]
        for r in rows:r['discrepancy_json']=json.loads(r['discrepancy_json'])
        return {'case_id':cid,'revision':c['revision'],'checks':rows}

    @app.get('/api/admin/statement-snapshots/{cid}')
    def list_snapshots(cid:str,u=Depends(m.auth)):
        m.admin(u)
        with store.connect() as db:
            m.get_case(db,cid,u,True)
            snaps=[dict(r) for r in db.execute('SELECT id,revision,calc_hash,recorded_by,recorded_at FROM statement_snapshots WHERE case_id=? ORDER BY revision',(cid,))]
        return {'case_id':cid,'snapshots':snaps}

    @app.post('/api/admin/rates/proposals')
    def propose_rate(p:RateProposalIn,u=Depends(m.auth_write)):
        m.admin(u)
        m.valid_date(p.effective_from)
        if p.tier_threshold is not None and p.tier_threshold<0: m.bad(422,'閾値は0以上です')
        try:
            r=Decimal(p.car_rate_yen_km)
        except (InvalidOperation,ValueError):m.bad(422,'車移動の距離単価が不正です')
        if not r.is_finite() or r<0 or r>1000: m.bad(422,'円/kmは0以上1000以下です')
        if not p.business.strip():m.bad(422,'事業名が必要です')
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            target=db.execute('SELECT id,role FROM users WHERE id=? AND active=1',(p.user_id,)).fetchone()
            if not target or target['role']!='staff':m.bad(422,'対象のスタッフIDが不正です')
            pending=db.execute("SELECT 1 FROM rate_proposals WHERE user_id=? AND business=? AND status='pending'",(p.user_id,p.business)).fetchone()
            if pending:m.bad(409,'先に未審査の単価変更申請を処理してください')
            last=db.execute('SELECT effective_from FROM rate_rules WHERE user_id=? AND business=? ORDER BY effective_from DESC LIMIT 1',(p.user_id,p.business)).fetchone()
            if last and p.effective_from<=last['effective_from']:m.bad(409,'適用開始日は現在の最新マスタより後にしてください')
            # Never retroactively alter a confirmed accounting month; use separate adjustment flow.
            confirmed=db.execute("SELECT 1 FROM cases WHERE user_id=? AND business=? AND period>=? AND status IN ('confirmed','receipt_pending','complete','disputed')",
                (p.user_id,p.business,p.effective_from[:7])).fetchone()
            if confirmed:m.bad(409,'確定済みの対象月への単価遡及は不可。調整・訂正フローで処理してください')
            pid=secrets.token_hex(12)
            db.execute('INSERT INTO rate_proposals VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(
                pid,p.user_id,p.business,p.day_rate,p.performance_unit_yen,p.tier_threshold,
                p.tier_day_rate,p.car_rate_yen_km,p.effective_from,'pending',u['id'],None,store.now(),None))
            m.audit(db,u['id'],None,'rate_change_proposed',{'proposal_id':pid,'staff_id':p.user_id,'start':p.effective_from})
        return {'ok':True,'id':pid,'status':'pending','message':'新単価は未適用です。別の管理者の承認が必要です'}

    @app.get('/api/admin/rates/proposals')
    def rate_proposals(u=Depends(m.auth)):
        m.admin(u)
        with store.connect() as db:
            return {'proposals':[dict(r) for r in db.execute('SELECT * FROM rate_proposals ORDER BY created_at DESC')]}

    @app.post('/api/owner/rates/proposals/{pid}/approve')
    def owner_apply_rate(pid:str,u=Depends(m.auth_write)):
        m.owner(u)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            p=db.execute('SELECT * FROM rate_proposals WHERE id=?',(pid,)).fetchone()
            if not p:m.bad(404,'単価申請がありません')
            if p['status']!='pending':m.bad(409,'審査済みの単価申請です')
            if p['proposer_id']==u['id']:m.bad(403,'単価を申請した本人は承認できません')
            last=db.execute('SELECT * FROM rate_rules WHERE user_id=? AND business=? ORDER BY effective_from DESC,version DESC LIMIT 1',
                (p['user_id'],p['business'])).fetchone()
            if last and p['effective_from']<=last['effective_from']:m.bad(409,'適用期間が重複しています')
            confirmed=db.execute("SELECT 1 FROM cases WHERE user_id=? AND business=? AND period>=? AND status IN ('confirmed','receipt_pending','complete','disputed')",
                (p['user_id'],p['business'],p['effective_from'][:7])).fetchone()
            if confirmed:m.bad(409,'既に確定済みの期間は単価を変更できません')
            if last:
                end=(date.fromisoformat(p['effective_from'])-timedelta(days=1)).isoformat()
                db.execute('UPDATE rate_rules SET effective_to=? WHERE id=?',(end,last['id']))
            version=int(last['version'])+1 if last else 1
            db.execute('INSERT INTO rate_rules VALUES(?,?,?,?,?,?,?,?,?,?,?)',(
                secrets.token_hex(12),p['user_id'],p['business'],p['day_rate'],p['performance_unit_yen'],
                p['tier_threshold'],p['tier_day_rate'],p['car_rate_yen_km'],version,p['effective_from'],None))
            db.execute("UPDATE rate_proposals SET status='approved',approved_by=?,reviewed_at=? WHERE id=?",(u['id'],store.now(),pid))
            invalidated=[]
            for c in db.execute("SELECT * FROM cases WHERE user_id=? AND business=? AND period>=? AND status IN ('submitted','reviewing','needs_reconciliation','staff_pending','owner_pending')",
                                (p['user_id'],p['business'],p['effective_from'][:7])).fetchall():
                m.invalidate_calc(db,c,u['id'],'rate_rule_changed_recalculation_required')
                invalidated.append(c['id'])
            m.audit(db,u['id'],None,'rate_change_approved',{'proposal_id':pid,'version':version,'staff_id':p['user_id'],'recalc_required':invalidated})
        return {'ok':True,'version':version,'effective_from':p['effective_from'],'recalculation_required':invalidated}

    @app.get('/api/admin/policies')
    def policy_statuses(u=Depends(m.auth)):
        m.admin(u)
        with store.connect() as db:
            return {'policies':[dict(r) for r in db.execute('SELECT * FROM policy_decisions ORDER BY user_id,business')],
                    'warning':'デモ規定の承認は正式な税処理・源泉徴収の承認を意味しません'}

    @app.post('/api/admin/cases/{cid}/contract-due')
    def set_contract_due(cid:str,p:DueInput,u=Depends(m.auth_write)):
        m.admin(u)
        m.valid_date(p.due_on)
        if len(p.policy_reference.strip())<4 or len(p.reason.strip())<3:m.bad(422,'契約条項の参照番号と変更理由を入力してください')
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            c=m.get_case(db,cid,u,True)
            old=db.execute('SELECT due_on FROM payment_due_dates WHERE case_id=?',(cid,)).fetchone()
            db.execute('INSERT INTO payment_due_dates VALUES(?,?,?,?,?) ON CONFLICT(case_id) DO UPDATE SET due_on=excluded.due_on,policy_reference=excluded.policy_reference,set_by=excluded.set_by,set_at=excluded.set_at',
                (cid,p.due_on,p.policy_reference,u['id'],store.now()))
            db.execute('INSERT INTO due_date_history VALUES(?,?,?,?,?,?,?)',(
                secrets.token_hex(12),cid,old['due_on'] if old else None,p.due_on,p.reason,u['id'],store.now()))
            m.audit(db,u['id'],cid,'contract_due_date_set',{'before':old['due_on'] if old else None,'after':p.due_on,'policy':p.policy_reference})
        return {'ok':True,'contract_due':p.due_on,'approval_state_unchanged':c['status']}

    @app.get('/api/admin/due-alerts')
    def due_alerts(on:str,u=Depends(m.auth)):
        m.admin(u)
        today=m.valid_date(on)
        with store.connect() as db:
            rows=db.execute('SELECT c.id,c.user_id,c.period,c.business,c.status,d.due_on,d.policy_reference FROM cases c LEFT JOIN payment_due_dates d ON d.case_id=c.id ORDER BY c.period DESC').fetchall()
            alerts=[]
            for item in rows:
                r=dict(item)
                if r['status']=='complete':continue
                if not r['due_on']:
                    r['alert']='due_date_undecided';r['days_until_due']=None
                else:
                    diff=(date.fromisoformat(r['due_on'])-today).days
                    r['days_until_due']=diff
                    r['alert']='overdue' if diff<0 else ('urgent' if diff<=1 else ('due_soon' if diff<=5 else 'future'))
                alerts.append(r)
        return {'as_of':on,'alerts':alerts,
                'warning':'契約支払期日は承認・再計算・差戻しによって自動延長されません'}

    @app.get('/api/admin/sheets-view/{view_name}.csv')
    def sheets_view(view_name:str,u=Depends(m.auth)):
        m.admin(u)
        if view_name not in ('monthly','transfers','exceptions','masters'):
            m.bad(404,'管理ビューは4種類です')
        with store.connect() as db:
            result=[]
            if view_name=='monthly':
                cols=['staff_id','period','business','status','calculated_yen','reconciliation','staff_approved_revision','owner_approved_revision','contract_due','scheduled_date','transfer_record_yen','receipt_confirmed_yen']
                for r in db.execute('SELECT c.*,d.due_on FROM cases c LEFT JOIN payment_due_dates d ON d.case_id=c.id ORDER BY c.period,c.user_id,c.business'):
                    paid=db.execute("SELECT SUM(CASE WHEN event_type IN ('refund','reversal') THEN -amount_yen WHEN event_type='failed' THEN 0 ELSE amount_yen END) AS n FROM payment_events WHERE case_id=?",(r['id'],)).fetchone()['n']
                    receipt=db.execute('SELECT received_yen FROM receipts WHERE case_id=? ORDER BY created_at DESC LIMIT 1',(r['id'],)).fetchone()
                    result.append([r['user_id'],r['period'],r['business'],r['status'],r['planned_net_yen'] if r['planned_net_yen'] is not None else '',
                                   r['reconciliation_status'],r['staff_approved_revision'] or '',r['owner_approved_revision'] or '',r['due_on'] or '',r['scheduled_date'] or '',paid or 0,receipt['received_yen'] if receipt else ''])
            elif view_name=='transfers':
                cols=['staff_id','period','business','scheduled_date','event_type','execution_date','amount_yen','bank_reference']
                for r in db.execute('SELECT c.user_id,c.period,c.business,c.scheduled_date,p.event_type,p.paid_on,p.amount_yen,p.reference FROM cases c LEFT JOIN payment_events p ON p.case_id=c.id ORDER BY c.period,c.user_id,p.paid_on'):
                    result.append(list(r))
            elif view_name=='exceptions':
                cols=['staff_id','period','business','status','reconciliation','contract_due','reason']
                for r in db.execute("SELECT c.*,d.due_on FROM cases c LEFT JOIN payment_due_dates d ON d.case_id=c.id WHERE c.status!='complete' OR c.reconciliation_status!='matched' ORDER BY c.period DESC"):
                    reasons=[]
                    if r['status']!='complete':reasons.append('not_completed')
                    if r['reconciliation_status']!='matched':reasons.append('not_independently_reconciled')
                    if not r['due_on']:reasons.append('payment_due_unset')
                    result.append([r['user_id'],r['period'],r['business'],r['status'],r['reconciliation_status'],r['due_on'] or '',','.join(reasons)])
            else:
                cols=['staff_id','business','rate_version','day_rate_yen','performance_unit_yen','tier_threshold','tier_day_rate_yen','car_rate_yen_km','effective_from','effective_to']
                for r in db.execute('SELECT * FROM rate_rules ORDER BY user_id,business,effective_from'):
                    result.append([r['user_id'],r['business'],r['version'],r['day_rate'],r['performance_unit_yen'],r['tier_threshold'] if r['tier_threshold'] is not None else '',
                                   r['tier_day_rate'] if r['tier_day_rate'] is not None else '',r['car_rate_yen_km'],r['effective_from'],r['effective_to'] or ''])
            db.execute('INSERT INTO export_events VALUES(?,?,?,?,?)',(secrets.token_hex(12),view_name,'read_only_csv',u['id'],store.now()))
            m.audit(db,u['id'],None,'admin_sheet_view_export',{'view':view_name,'rows':len(result)})
        buffer=io.StringIO();wr=csv.writer(buffer,lineterminator='\r\n')
        wr.writerow(cols)
        for row in result:wr.writerow([m._csv_safe(x) for x in row])
        return Response('\ufeff'+buffer.getvalue(),media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition':f'attachment; filename="sheets-{view_name}.csv"',
                                 'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})

    @app.get('/api/admin/exports-log')
    def exports_log(u=Depends(m.auth)):
        m.admin(u)
        with store.connect() as db:
            return {'exports':[dict(r) for r in db.execute('SELECT * FROM export_events ORDER BY created_at DESC LIMIT 200')]}
