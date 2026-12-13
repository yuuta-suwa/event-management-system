"""Ver.3.4 management-only, privacy-reduced monthly dashboard.

Population policy for this demo: a person/business pair is expected when an
active staff account has an approved rate period overlapping the month. Existing
cases are also retained, even if a contract/account was later closed. This is a
proxy for a formal monthly assignment roster; leave/zero-work exemptions and
contract termination still require an approved business rule before production.

Counts use cases (person x business x month), never mix people with cases, and
never interpret a notification record as a person's business confirmation.
"""
from __future__ import annotations

import hashlib
import os
import re
from calendar import monthrange
from datetime import date, datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from .db import hash_password

JST = ZoneInfo('Asia/Tokyo')
MANAGEMENT_SCHEMA = '''
CREATE TABLE IF NOT EXISTS management_access(
 user_id TEXT PRIMARY KEY REFERENCES users(id),
 read_only INTEGER NOT NULL DEFAULT 0 CHECK(read_only IN (0,1)),
 scope_type TEXT NOT NULL CHECK(scope_type IN ('all','business')),
 business TEXT,
 CHECK((scope_type='all' AND business IS NULL) OR
       (scope_type='business' AND business IS NOT NULL AND length(trim(business)) BETWEEN 1 AND 60))
);
'''


def init_management(db, seed_demo: bool = False):
    """Create the additive table; never convert an existing account's privileges."""
    db.executescript(MANAGEMENT_SCHEMA)
    if seed_demo and os.getenv('DEMO_MODE') == '1':
        # Identity and view-only grant are atomic: a crash must never leave the
        # shared demo login as a full-access legacy administrator.
        db.execute('SAVEPOINT management_viewer_seed')
        try:
            existing = db.execute("SELECT id FROM users WHERE id='u_viewer' OR login='viewer01'").fetchone()
            if existing is None:
                # It is a capability of the existing management category, not a third
                # public role. This account must be blocked at the central API gate.
                db.execute('INSERT INTO users VALUES(?,?,?,?,?,?,1)',
                           ('u_viewer', 'viewer01', 'サンプル監督者', 'admin', 0,
                            hash_password('Demo-Only!2026')))
                db.execute('INSERT INTO management_access VALUES(?,?,?,?)',
                           ('u_viewer', 1, 'business', '通信事業'))
            db.execute('RELEASE SAVEPOINT management_viewer_seed')
        except BaseException:
            db.execute('ROLLBACK TO SAVEPOINT management_viewer_seed')
            db.execute('RELEASE SAVEPOINT management_viewer_seed')
            raise


def normalize_scope(scope=None):
    if scope is None:
        return {'scope_type': 'all', 'business': None}
    if not isinstance(scope, dict):
        raise HTTPException(422, '閲覧範囲が不正です')
    kind = scope.get('scope_type')
    business = scope.get('business')
    if kind == 'all' and business is None:
        return {'scope_type': kind, 'business': None}
    if kind == 'business' and isinstance(business, str) and 1 <= len(business.strip()) <= 60:
        return {'scope_type': kind, 'business': business.strip()}
    raise HTTPException(422, '閲覧範囲が不正です')


def get_access(db, user):
    """Return fresh server-side capabilities. Request parameters cannot widen them."""
    if not user or user.get('role') != 'admin' or not user.get('active', 1):
        raise HTTPException(403, '管理状況を閲覧する権限が必要です')
    # Active state and role are rechecked instead of trusting an old session copy.
    current = db.execute('SELECT role,active FROM users WHERE id=?', (user['id'],)).fetchone()
    if not current or current['role'] != 'admin' or not current['active']:
        raise HTTPException(403, '管理状況を閲覧する権限が必要です')
    row = db.execute('SELECT read_only,scope_type,business FROM management_access WHERE user_id=?',
                     (user['id'],)).fetchone()
    if row is None:
        # Legacy Ver3.3 administrators were full-access. New observers must always
        # have an explicit row created atomically with their account.
        return {'read_only': False, 'scope_type': 'all', 'business': None}
    # Existing financial APIs are full-company only. A business-limited grant
    # is always view-only until each write API supports that scope explicitly.
    return {'read_only': bool(row['read_only']) or row['scope_type'] != 'all',
            **normalize_scope(dict(row))}


def ensure_management_access(db, user):
    return get_access(db, user)


def _period_bounds(period):
    if not isinstance(period, str) or not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])', period):
        raise HTTPException(422, '対象月はYYYY-MMで指定してください')
    year, month = map(int, period.split('-'))
    return period + '-01', f'{period}-{monthrange(year, month)[1]:02d}'


def _as_date(on):
    if on is None:
        return datetime.now(JST).date()
    if isinstance(on, datetime):
        if on.tzinfo is None:
            raise HTTPException(422, '日時にはタイムゾーンを指定してください')
        return on.astimezone(JST).date()
    if isinstance(on, date):
        return on
    try:
        return date.fromisoformat(on)
    except (TypeError, ValueError):
        raise HTTPException(422, '集計日はYYYY-MM-DDで指定してください')


def _payment_hash(payments):
    # Exact counterpart of main.pay_revision; the query uses created_at,id order.
    material = '|'.join(f"{r['id']}:{r['event_type']}:{r['amount_yen']}" for r in payments)
    return hashlib.sha256(material.encode()).hexdigest()


STAGE_LABELS = {
    'not_started': '未作成', 'draft': '下書き', 'returned': '差戻し',
    'submitted': '申請確認待ち', 'reviewing': '審査中',
    'needs_reconciliation': '独立照合・受理待ち', 'staff_pending': '本人確認待ち',
    'owner_pending': '社長確認待ち', 'confirmed': '振込記録待ち',
    'receipt_pending': '本人着金確認待ち', 'disputed': '差異対応中',
    'complete': '完了', 'integrity_review': '記録の整合確認が必要',
}
NEXT_ACTIONS = {
    'not_started': '対象者へ申請を依頼', 'draft': '本人の入力・提出を待つ',
    'returned': '差戻し理由を確認し本人の修正を待つ',
    'submitted': '稼働・実績・交通費を審査', 'reviewing': '審査を完了',
    'needs_reconciliation': '経理CSVと照合し受理', 'staff_pending': '本人の明細確認を待つ',
    'owner_pending': '社長が同一明細版を承認', 'confirmed': '経理の振込実行後に記録',
    'receipt_pending': '本人の受取額確認を待つ', 'disputed': '差異の原因を調査・解消',
    'complete': '履歴を参照', 'integrity_review': '履歴・承認版・差異を管理者が確認',
}
ISSUE_LABELS = {
    'reconciliation_mismatch': '照合差異', 'open_dispute': '未解決の入金差異',
    'payment_failed': '振込失敗記録あり', 'payment_amount_mismatch': '会社記録額の差異',
    'stale_receipt': '振込記録変更後の再確認待ち', 'invalid_completion': '完了記録の整合不備',
    'invalid_approval': '明細版と承認の不整合', 'missing_master': '当月有効マスタなし',
    'unknown_status': '未定義状態', 'payment_overdue': '契約支払期日超過',
}


def _get_summary(db, period, scope=None, include_actions=False, on=None):
    """Read-only aggregate. Safe default excludes names, case IDs and all money.

    `scope` must be derived from get_access(), never directly from URL parameters.
    All sensitive detail is in actions and only when explicitly requested by the
    trusted full-administrator route. A notification caller must leave include_actions off.
    """
    start, end = _period_bounds(period)
    access = normalize_scope(scope)
    day = _as_date(on)
    params = [end, start]
    scope_sql = ''
    if access['scope_type'] == 'business':
        scope_sql = ' AND r.business=?'
        params.append(access['business'])
    expected = {(r['user_id'], r['business']): dict(r) for r in db.execute(
        "SELECT DISTINCT r.user_id,r.business,u.full_name FROM rate_rules r "
        "JOIN users u ON u.id=r.user_id WHERE u.role='staff' AND u.active=1 "
        'AND r.effective_from<=? AND (r.effective_to IS NULL OR r.effective_to>=?)' + scope_sql,
        params)}
    sql = 'SELECT c.*,u.full_name FROM cases c JOIN users u ON u.id=c.user_id WHERE c.period=?'
    params = [period]
    if access['scope_type'] == 'business':
        sql += ' AND c.business=?'
        params.append(access['business'])
    rows = [dict(r) for r in db.execute(sql + ' ORDER BY c.user_id,c.business', params)]
    actual = {(c['user_id'], c['business']): c for c in rows}
    pairs = set(expected) | set(actual)
    keys = ('total', 'submitted', 'unsubmitted', 'not_started', 'draft', 'returned',
            'matched', 'mismatched', 'unreconciled', 'staff_approved', 'owner_approved',
            'accounting_accepted', 'company_transfer_recorded', 'company_transfer_complete',
            'receipt_confirmed', 'complete', 'incomplete', 'exceptions', 'overdue')
    count = dict.fromkeys(keys, 0)
    count['total'] = len(pairs)
    stages = dict.fromkeys(STAGE_LABELS, 0)
    issue_counts = dict.fromkeys(ISSUE_LABELS, 0)
    actions = []
    latest_update = None

    for pair in sorted(pairs):
        c = actual.get(pair)
        reasons = set()
        complete = False
        overdue = False
        # Display-only classification for full administrators' drill-down lists.
        # Mirrors the mutually exclusive matched/mismatched/unreconciled counts.
        reconciliation = 'unreconciled'
        if c is None:
            stage = 'not_started'
            count['not_started'] += 1
            count['unsubmitted'] += 1
            count['unreconciled'] += 1
        else:
            status = c['status']
            stage = status if status in STAGE_LABELS else 'integrity_review'
            if status not in STAGE_LABELS:
                reasons.add('unknown_status')
            if pair not in expected:
                reasons.add('missing_master')
            if not latest_update or c['updated_at'] > latest_update:
                latest_update = c['updated_at']
            if status in ('draft', 'returned'):
                count[status] += 1
                count['unsubmitted'] += 1
            else:
                count['submitted'] += 1
            checks = db.execute(
                'SELECT * FROM external_checks WHERE case_id=? AND revision=? AND calc_hash=? '
                'ORDER BY imported_at DESC,rowid DESC',
                (c['id'], c['revision'], c['calc_hash'])).fetchall()
            selected = checks[0] if checks else None
            # Previously selected accepted source is authoritative only while it
            # belongs to this revision/hash. A new contrary import is an exception.
            mismatch = bool(selected and not selected['matches'])
            matched = bool(selected and selected['matches'] and not mismatch)
            if mismatch:
                count['mismatched'] += 1
                reasons.add('reconciliation_mismatch')
                reconciliation = 'mismatch'
            elif matched:
                count['matched'] += 1
                reconciliation = 'matched'
            else:
                count['unreconciled'] += 1
            accepted_source = next((x for x in checks if x['source_id'] == c['reconciliation_source'] and x['matches']), None)
            accepted = bool(accepted_source and c['accounting_accepted_at'] and
                            c['reconciliation_status'] == 'matched' and matched)
            count['accounting_accepted'] += int(accepted)
            staff_ok = bool(c['calc_hash'] and accepted and c['staff_approved_revision'] == c['revision'])
            owner_ok = bool(staff_ok and c['owner_approved_revision'] == c['revision'] and c['confirmed_at'])
            count['staff_approved'] += int(staff_ok)
            count['owner_approved'] += int(owner_ok)
            if (c['staff_approved_revision'] is not None and not staff_ok) or \
               (c['owner_approved_revision'] is not None and not owner_ok):
                reasons.add('invalid_approval')

            payments = [dict(r) for r in db.execute(
                'SELECT * FROM payment_events WHERE case_id=? ORDER BY created_at,id', (c['id'],))]
            transfers = [p for p in payments if p['event_type'] in ('transfer', 'additional')]
            total_paid = sum(p['amount_yen'] * (-1 if p['event_type'] in ('refund', 'reversal') else 1)
                             for p in payments if p['event_type'] != 'failed')
            has_transfer = bool(transfers)
            count['company_transfer_recorded'] += int(has_transfer)
            paid_in_full = bool(has_transfer and owner_ok and c['planned_net_yen'] is not None and
                                total_paid == c['planned_net_yen'])
            count['company_transfer_complete'] += int(paid_in_full)
            if any(p['event_type'] == 'failed' for p in payments):
                # There is no resolved-failure field in Ver3.3. Fail conservatively;
                # add an explicit remediation record before hiding this alert.
                reasons.add('payment_failed')
            if has_transfer and c['planned_net_yen'] is not None and total_paid != c['planned_net_yen']:
                reasons.add('payment_amount_mismatch')
            receipt = db.execute('SELECT * FROM receipts WHERE case_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1',
                                 (c['id'],)).fetchone()
            receipt_ok = bool(receipt and receipt['matches'] and paid_in_full and
                              receipt['received_yen'] == total_paid and
                              receipt['confirmed_by'] == c['user_id'] and
                              receipt['payment_revision'] == _payment_hash(payments))
            if receipt and receipt['payment_revision'] != _payment_hash(payments):
                reasons.add('stale_receipt')
            open_dispute = db.execute("SELECT 1 FROM disputes WHERE case_id=? AND status!='resolved' LIMIT 1",
                                      (c['id'],)).fetchone()
            if open_dispute:
                reasons.add('open_dispute')
            # An open dispute/failed bank record cannot be summarized as confirmed.
            confirmed_receipt = receipt_ok and not open_dispute and 'payment_failed' not in reasons
            count['receipt_confirmed'] += int(confirmed_receipt)
            complete = bool(status == 'complete' and confirmed_receipt and owner_ok and not reasons)
            if status == 'complete' and not complete:
                reasons.add('invalid_completion')
                stage = 'integrity_review'
            due = db.execute('SELECT due_on FROM payment_due_dates WHERE case_id=?', (c['id'],)).fetchone()
            # Contract pay deadline is independent from approval/receipt status.
            # A paid-in-full record is not overdue solely because receipt is pending.
            if due and date.fromisoformat(due['due_on']) < day and not paid_in_full:
                overdue = True
                reasons.add('payment_overdue')
                count['overdue'] += 1
            if reasons and stage == 'complete':
                stage = 'integrity_review'

        if complete:
            count['complete'] += 1
        else:
            count['incomplete'] += 1
        if reasons:
            count['exceptions'] += 1
        for reason in reasons:
            issue_counts[reason] += 1
        stages[stage] += 1
        if include_actions and not complete:
            actions.append({
                'case_id': c['id'] if c else None,
                'person_name': c['full_name'] if c else expected[pair]['full_name'],
                'period': period, 'business': pair[1], 'status': c['status'] if c else 'not_started',
                'stage_label': STAGE_LABELS[stage],
                'next_action': '契約支払期日を確認し未払対応' if overdue else
                    '差異・承認・入金記録の整合を確認' if reasons else NEXT_ACTIONS[stage],
                'href': '/?case=' + quote(c['id'], safe='') + '&view=statement' if c else '/?view=claims',
                'severity': 'danger' if reasons else 'warning' if stage == 'returned' else 'info',
                'issue_keys': sorted(reasons),
                'reconciliation': reconciliation,
            })
    actions.sort(key=lambda a: ({'danger': 0, 'warning': 1, 'info': 2}[a['severity']], a['person_name'], a['business']))
    cards = [
        {'key': 'submitted', 'title': '申請済', 'value': count['submitted'], 'total': count['total'],
         'secondary': f"未提出 {count['unsubmitted']}件（未作成 {count['not_started']}・下書き {count['draft']}・差戻し {count['returned']}）",
         'tone': 'success' if count['total'] and count['unsubmitted'] == 0 else 'neutral'},
        {'key': 'matched', 'title': '照合一致', 'value': count['matched'], 'total': count['total'],
         'secondary': f"差異 {count['mismatched']}件 / 未照合 {count['unreconciled']}件",
         'tone': 'danger' if count['mismatched'] else 'success' if count['total'] and count['matched'] == count['total'] else 'neutral'},
        {'key': 'owner_approved', 'title': '双方確認済', 'value': count['owner_approved'], 'total': count['total'],
         'secondary': f"本人確認 {count['staff_approved']}件 / 社長確認 {count['owner_approved']}件",
         'tone': 'neutral'},
        {'key': 'company_transfer_recorded', 'title': '会社振込記録', 'value': count['company_transfer_recorded'], 'total': count['total'],
         'secondary': f"確定額と記録額が一致 {count['company_transfer_complete']}件（銀行照会ではありません）", 'tone': 'neutral'},
        {'key': 'receipt_confirmed', 'title': '本人着金確認', 'value': count['receipt_confirmed'], 'total': count['total'],
         'secondary': f"全工程完了 {count['complete']}件 / 未完了 {count['incomplete']}件", 'tone': 'neutral'},
        {'key': 'exceptions', 'title': '要対応', 'value': count['exceptions'], 'total': count['total'],
         'secondary': f"うち支払期日超過 {count['overdue']}件", 'tone': 'danger' if count['exceptions'] else 'neutral'},
    ]
    return {
        'period': period, 'generated_at': datetime.now(JST).isoformat(timespec='seconds'),
        'as_of_date': day.isoformat(), 'data_updated_at': latest_update,
        'scope': {**access, 'label': '全事業' if access['scope_type'] == 'all' else access['business']},
        'population': {'expected_cases': len(pairs), 'people': len({p[0] for p in pairs}),
                       'created_cases': len(actual), 'missing_cases': len(pairs) - len(actual),
                       'rate_expected_cases': len(expected), 'cases_without_active_master': len(set(actual)-set(expected))},
        'summary': count, 'cards': cards,
        'stages': [{'key': key, 'label': STAGE_LABELS[key], 'count': value} for key, value in stages.items()],
        'issues': [{'key': key, 'label': ISSUE_LABELS[key], 'count': value} for key, value in issue_counts.items() if value],
        'actions': actions[:100], 'actions_total': len(actions),
        'notice': '件数は「本人×事業×対象月」です。会社の振込記録と本人の着金申告は別管理です。銀行への照会は行っていません。',
        'basis': '当月に有効な報酬マスタがある在籍者と、当月の既存案件の和集合。休業・申請免除等の正式な月次対象者管理は未実装です。',
    }


def get_summary(db, period, scope=None, include_actions=False, on=None):
    """Collect one consistent SQLite snapshot, preserving a caller transaction.

    A read-only capability explicitly suppresses individual actions even if a
    caller mistakenly asks for them. The route must still derive scope from DB.
    """
    if isinstance(scope, dict) and scope.get('read_only'):
        include_actions = False
    own_transaction = not db.in_transaction
    if own_transaction:
        db.execute('BEGIN')
    try:
        return _get_summary(db, period, scope, include_actions, on)
    finally:
        if own_transaction:
            db.rollback()
