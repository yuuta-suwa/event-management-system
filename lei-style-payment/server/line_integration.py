"""Opt-in management summaries. Offline by default; never executes bank operations.

Only a standalone worker may call dispatch(). HTTP handlers may link, configure,
preview and queue messages. Provider acceptance is not delivery/read confirmation.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

JST = ZoneInfo('Asia/Tokyo')
UTC = timezone.utc
PUSH_URL = 'https://api.line.me/v2/bot/message/push'
LINE_SCHEMA = '''
CREATE TABLE IF NOT EXISTS line_recipients(
 user_id TEXT PRIMARY KEY REFERENCES users(id), label TEXT NOT NULL,
 line_user_id TEXT UNIQUE, active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0,1)),
 link_state TEXT NOT NULL DEFAULT 'unlinked' CHECK(link_state IN ('unlinked','pending','verified')),
 scope_type TEXT NOT NULL DEFAULT 'all' CHECK(scope_type IN ('all','business')),
 scope_business TEXT, revision INTEGER NOT NULL DEFAULT 1,
 linked_at TEXT, approved_by TEXT REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 CHECK((scope_type='all' AND scope_business IS NULL) OR (scope_type='business' AND length(scope_business)>0)));
CREATE TABLE IF NOT EXISTS line_link_codes(
 code_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT);
CREATE TABLE IF NOT EXISTS line_webhook_events(
 event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL, processed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS line_outbox(
 id TEXT PRIMARY KEY, recipient_user_id TEXT NOT NULL REFERENCES users(id),
 recipient_revision INTEGER NOT NULL, line_user_id TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('daily','exception')), period TEXT NOT NULL, event_key TEXT NOT NULL,
 payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL, retry_key TEXT NOT NULL UNIQUE,
 state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','inflight','retry','accepted','dry_run','failed','cancelled','expired','budget_blocked')),
 attempts INTEGER NOT NULL DEFAULT 0, available_at TEXT NOT NULL, lease_until TEXT, claimed_by TEXT,
 first_attempt_at TEXT, last_http_status INTEGER, last_error_code TEXT,
 created_at TEXT NOT NULL, finished_at TEXT,
 UNIQUE(recipient_user_id,kind,event_key));
CREATE INDEX IF NOT EXISTS line_outbox_dispatch ON line_outbox(state,available_at,lease_until);
CREATE TABLE IF NOT EXISTS line_budget_reservations(
 queue_id TEXT NOT NULL REFERENCES line_outbox(id), local_month TEXT NOT NULL, reserved_at TEXT NOT NULL,
 PRIMARY KEY(queue_id,local_month));
'''


class LineError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def init_line(db):
    db.executescript(LINE_SCHEMA)
    # Upgrade the early Ver3.4 development shape; a cross-month retry reserves
    # budget in BOTH months because the first attempt may or may not have landed.
    columns = list(db.execute('PRAGMA table_info(line_budget_reservations)'))
    if next(row['pk'] for row in columns if row['name'] == 'local_month') == 0:
        with atomic(db):
            db.execute('ALTER TABLE line_budget_reservations RENAME TO line_budget_reservations_old')
            db.execute('CREATE TABLE line_budget_reservations(queue_id TEXT NOT NULL REFERENCES line_outbox(id),local_month TEXT NOT NULL,reserved_at TEXT NOT NULL,PRIMARY KEY(queue_id,local_month))')
            db.execute('INSERT INTO line_budget_reservations SELECT * FROM line_budget_reservations_old')
            db.execute('DROP TABLE line_budget_reservations_old')


def utc_time(value=None):
    value = value or datetime.now(UTC)
    if value.tzinfo is None:
        raise LineError('Timezone-aware datetime required')
    return value.astimezone(UTC)


def stamp(value):
    return utc_time(value).isoformat(timespec='seconds')


@contextmanager
def atomic(db):
    """Usable within an existing transaction without committing the caller's work."""
    nested = db.in_transaction
    name = 'line_' + secrets.token_hex(6)
    db.execute('SAVEPOINT ' + name if nested else 'BEGIN IMMEDIATE')
    try:
        yield
        db.execute('RELEASE SAVEPOINT ' + name if nested else 'COMMIT')
    except BaseException:
        if nested:
            db.execute('ROLLBACK TO SAVEPOINT ' + name)
            db.execute('RELEASE SAVEPOINT ' + name)
        else:
            db.execute('ROLLBACK')
        raise


def _audit(db, actor, action, detail):
    # Details intentionally contain no code, channel secret, token or LINE user ID.
    db.execute('INSERT INTO audits VALUES(?,?,?,?,?,?)',
               (uuid.uuid4().hex, actor, None, action,
                json.dumps(detail, ensure_ascii=False), stamp(utc_time())))


def _access(db, user_id):
    user = db.execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone()
    if not user or not user['active'] or user['role'] != 'admin':
        raise LineError('管理側の閲覧権限が必要です', 403)
    access = {'scope_type': 'all', 'business': None}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='management_access'").fetchone():
        row = db.execute('SELECT * FROM management_access WHERE user_id=?', (user_id,)).fetchone()
        if row:
            access = dict(row)
    return user, access


def _check_scope(db, user_id, scope_type, business):
    _, allowed = _access(db, user_id)
    if scope_type not in ('all', 'business'):
        raise LineError('通知対象の範囲が不正です')
    if scope_type == 'all' and business is not None:
        raise LineError('全体集計の事業指定は空欄にしてください')
    if scope_type == 'business' and (not isinstance(business, str) or not business.strip() or len(business) > 100):
        raise LineError('担当事業を指定してください')
    if allowed['scope_type'] == 'business' and (scope_type != 'business' or business != allowed['business']):
        raise LineError('通知範囲が利用者の閲覧権限を超えています', 403)


def _owner(db, actor_id):
    user, access = _access(db, actor_id)
    if not user['owner_flag'] or access.get('read_only', 0) or access.get('scope_type') != 'all':
        raise LineError('社長権限が必要です', 403)


def _safe_recipient(row):
    if row is None:
        return None
    keys = ('user_id', 'label', 'link_state', 'scope_type', 'scope_business', 'revision', 'linked_at', 'updated_at')
    result = {key: row[key] for key in keys}
    result.update(active=bool(row['active']), linked=bool(row['line_user_id']))
    return result


def list_recipients(db):
    return [_safe_recipient(row) for row in db.execute('SELECT * FROM line_recipients ORDER BY label,user_id')]


def _cancel_queued(db, user_id, reason, now):
    db.execute("UPDATE line_outbox SET state='cancelled',last_error_code=?,finished_at=? WHERE recipient_user_id=? AND state IN ('queued','retry','inflight','budget_blocked')",
               (reason, stamp(now), user_id))


def configure_recipient(db, actor_id, user_id, label, scope_type='all', scope_business=None, active=False, now_dt=None):
    now = utc_time(now_dt)
    if not isinstance(label, str) or not label.strip() or len(label) > 80:
        raise LineError('表示名は1〜80文字です')
    if type(active) is not bool:
        raise LineError('有効・無効を指定してください')
    with atomic(db):
        _owner(db, actor_id)
        _check_scope(db, user_id, scope_type, scope_business)
        row = db.execute('SELECT * FROM line_recipients WHERE user_id=?', (user_id,)).fetchone()
        if active and (not row or not row['line_user_id']):
            raise LineError('本人のLINE連携後に有効化してください', 409)
        if row:
            changed = bool(row['active']) != active or row['scope_type'] != scope_type or row['scope_business'] != scope_business
            db.execute('UPDATE line_recipients SET label=?,scope_type=?,scope_business=?,active=?,link_state=?,approved_by=?,revision=revision+?,updated_at=? WHERE user_id=?',
                       (label.strip(), scope_type, scope_business, int(active),
                        'verified' if active else row['link_state'], actor_id if active else row['approved_by'],
                        int(changed), stamp(now), user_id))
            if changed:
                _cancel_queued(db, user_id, 'RECIPIENT_CHANGED', now)
        else:
            db.execute('INSERT INTO line_recipients(user_id,label,scope_type,scope_business,created_at,updated_at) VALUES(?,?,?,?,?,?)',
                       (user_id, label.strip(), scope_type, scope_business, stamp(now), stamp(now)))
        _audit(db, actor_id, 'line_recipient_configured', {'user_id': user_id, 'active': active, 'scope_type': scope_type, 'business': scope_business})
    return _safe_recipient(db.execute('SELECT * FROM line_recipients WHERE user_id=?', (user_id,)).fetchone())


def create_link_code(db, user_id, now_dt=None):
    now = utc_time(now_dt)
    code = secrets.token_urlsafe(24)
    expires = now + timedelta(minutes=10)
    with atomic(db):
        _access(db, user_id)
        if not db.execute('SELECT 1 FROM line_recipients WHERE user_id=?', (user_id,)).fetchone():
            raise LineError('先に社長がLINE通知先へ登録してください', 409)
        db.execute('UPDATE line_link_codes SET used_at=? WHERE user_id=? AND used_at IS NULL', (stamp(now), user_id))
        db.execute('INSERT INTO line_link_codes VALUES(?,?,?,?,NULL)',
                   (hashlib.sha256(code.encode()).hexdigest(), user_id, stamp(now), stamp(expires)))
        _audit(db, user_id, 'line_link_code_issued', {'expires_at': stamp(expires)})
    return {'code': code, 'expires_at': stamp(expires)}


def process_webhook(db, raw: bytes, signature: str, secret: str, now_dt=None):
    now = utc_time(now_dt)
    if not secret:
        raise LineError('LINE Webhookは未設定です', 503)
    if len(raw) > 1024 * 1024:
        raise LineError('Webhookが大きすぎます', 413)
    expected = base64.b64encode(hmac.new(secret.encode(), raw, hashlib.sha256).digest()).decode()
    if not signature or not hmac.compare_digest(expected, signature):
        raise LineError('Webhook署名が無効です', 403)
    try:
        body = json.loads(raw)
    except (UnicodeError, ValueError):
        raise LineError('Webhook形式が不正です')
    events = body.get('events') if isinstance(body, dict) else None
    if not isinstance(events, list) or len(events) > 100:
        raise LineError('Webhookイベント形式が不正です')
    counts = {'processed': 0, 'linked': 0, 'ignored': 0, 'duplicates': 0}
    with atomic(db):
        for event in events:
            if not isinstance(event, dict):
                counts['ignored'] += 1
                continue
            event_id = event.get('webhookEventId', '')
            source = event.get('source', {})
            kind = event.get('type', '')
            if not isinstance(event_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{10,128}', event_id):
                counts['ignored'] += 1
                continue
            if not isinstance(source, dict) or source.get('type') != 'user' or not re.fullmatch(r'U[0-9a-fA-F]{32}', str(source.get('userId', ''))):
                counts['ignored'] += 1
                continue
            inserted = db.execute('INSERT OR IGNORE INTO line_webhook_events VALUES(?,?,?)',
                                  (event_id, str(kind)[:40], stamp(now)))
            if not inserted.rowcount:
                counts['duplicates'] += 1
                continue
            counts['processed'] += 1
            line_id = source['userId']
            if kind == 'unfollow':
                recipient = db.execute('SELECT user_id FROM line_recipients WHERE line_user_id=?', (line_id,)).fetchone()
                if recipient:
                    db.execute('UPDATE line_recipients SET active=0,revision=revision+1,updated_at=? WHERE user_id=?', (stamp(now), recipient['user_id']))
                    _cancel_queued(db, recipient['user_id'], 'UNFOLLOWED', now)
                continue
            message = event.get('message', {})
            text = message.get('text', '') if isinstance(message, dict) else ''
            match = re.fullmatch(r'連携\s+([A-Za-z0-9_-]{32})', text.strip()) if isinstance(text, str) and kind == 'message' else None
            if not match or message.get('type') != 'text':
                counts['ignored'] += 1
                continue
            code_hash = hashlib.sha256(match.group(1).encode()).hexdigest()
            code = db.execute('SELECT * FROM line_link_codes WHERE code_hash=? AND used_at IS NULL AND expires_at>?', (code_hash, stamp(now))).fetchone()
            if not code:
                counts['ignored'] += 1
                continue
            recipient = db.execute('SELECT * FROM line_recipients WHERE user_id=?', (code['user_id'],)).fetchone()
            try:
                if not recipient:
                    raise LineError('未登録', 403)
                _check_scope(db, code['user_id'], recipient['scope_type'], recipient['scope_business'])
            except LineError:
                counts['ignored'] += 1
                continue
            occupied = db.execute('SELECT user_id FROM line_recipients WHERE line_user_id=? AND user_id<>?', (line_id, code['user_id'])).fetchone()
            if occupied:
                counts['ignored'] += 1
                continue
            db.execute('UPDATE line_link_codes SET used_at=? WHERE code_hash=?', (stamp(now), code_hash))
            db.execute("UPDATE line_recipients SET line_user_id=?,active=0,link_state='pending',revision=revision+1,linked_at=?,updated_at=?,approved_by=NULL WHERE user_id=?",
                       (line_id, stamp(now), stamp(now), code['user_id']))
            _cancel_queued(db, code['user_id'], 'LINE_RELINKED', now)
            _audit(db, code['user_id'], 'line_link_pending', {})
            counts['linked'] += 1
    return counts


@dataclass(frozen=True)
class LineConfig:
    mode: str = 'dry_run'
    channel_token: str = field(default='', repr=False)
    channel_secret: str = field(default='', repr=False)
    dashboard_url: str = ''
    enable_live: bool = False
    monthly_budget: int = 150
    max_attempts: int = 5
    demo_mode: bool = True

    @classmethod
    def from_env(cls):
        try:
            result = cls(os.getenv('LINE_MODE', 'dry_run'), os.getenv('LINE_CHANNEL_ACCESS_TOKEN', ''),
                         os.getenv('LINE_CHANNEL_SECRET', ''), os.getenv('LINE_DASHBOARD_URL', ''),
                         os.getenv('LINE_ENABLE_LIVE_SEND') == '1', int(os.getenv('LINE_MONTHLY_BUDGET', '150')),
                         int(os.getenv('LINE_MAX_ATTEMPTS', '5')), os.getenv('DEMO_MODE', '1') == '1')
        except ValueError:
            raise LineError('LINE予算・試行回数の設定が不正です')
        if result.mode not in ('off', 'dry_run', 'live') or not 1 <= result.monthly_budget <= 100000 or not 1 <= result.max_attempts <= 10:
            raise LineError('LINE配信設定が不正です')
        return result

    @property
    def live_ready(self):
        parsed = urlparse(self.dashboard_url)
        return bool(self.mode == 'live' and self.enable_live and self.channel_token and self.channel_secret
                    and parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password
                    and not parsed.query and not parsed.fragment and not self.demo_mode)


COUNT_KEYS = ('total', 'submitted', 'unsubmitted', 'not_started', 'draft', 'returned', 'matched', 'mismatched',
              'unreconciled', 'staff_approved', 'owner_approved', 'accounting_accepted', 'company_transfer_recorded',
              'company_transfer_complete', 'receipt_confirmed', 'complete', 'incomplete', 'exceptions', 'overdue')


def safe_counts(summary):
    raw = summary.get('summary', {})
    return {key: raw[key] if type(raw.get(key)) is int and 0 <= raw[key] <= 10000000 else 0 for key in COUNT_KEYS}


def make_flex(summary, period, scope_type='all', scope_business=None, dashboard_url='', now_dt=None):
    now = utc_time(now_dt)
    counts = safe_counts(summary)
    completed = counts['total'] > 0 and counts['complete'] == counts['total'] and counts['incomplete'] == 0
    title = f'{period} ' + ('全件完了' if completed else '報酬管理状況')
    asof = now.astimezone(JST).strftime('%m/%d %H:%M JST')
    labels = [
        ('申請済み', f"{counts['submitted']} / {counts['total']}件"),
        ('差異あり / 未照合', f"{counts['mismatched']} / {counts['unreconciled']}件"),
        ('本人確認 / 双方合意', f"{counts['staff_approved']} / {counts['owner_approved']}件"),
        ('会社振込記録 / 全額記録', f"{counts['company_transfer_recorded']} / {counts['company_transfer_complete']}件"),
        ('本人の着金確認', f"{counts['receipt_confirmed']}件"),
        ('要対応 / 期限超過', f"{counts['exceptions']} / {counts['overdue']}件"),
    ]
    lines = [{'type': 'box', 'layout': 'horizontal', 'contents': [
        {'type': 'text', 'text': label, 'size': 'sm', 'color': '#64748B', 'flex': 6, 'wrap': True},
        {'type': 'text', 'text': value, 'size': 'sm', 'weight': 'bold', 'align': 'end', 'flex': 4, 'wrap': True},
    ]} for label, value in labels]
    bubble = {'type': 'bubble', 'body': {'type': 'box', 'layout': 'vertical', 'spacing': 'md', 'contents': [
        {'type': 'text', 'text': 'LEI STYLE / MANAGEMENT', 'size': 'xs', 'color': '#64748B'},
        {'type': 'text', 'text': title, 'weight': 'bold', 'size': 'lg', 'wrap': True},
        {'type': 'text', 'text': ('全体' if scope_type == 'all' else scope_business) + ' · ' + asof, 'size': 'xs', 'color': '#64748B', 'wrap': True},
        {'type': 'separator'}, *lines,
        {'type': 'text', 'text': '振込記録と本人の着金確認は別工程です。通知後の最新状況は詳細で確認してください。', 'size': 'xxs', 'color': '#64748B', 'wrap': True},
    ]}}
    parsed = urlparse(dashboard_url)
    if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment:
        # No auth material or individual identifiers in link. Login is always required.
        bubble['footer'] = {'type': 'box', 'layout': 'vertical', 'contents': [
            {'type': 'button', 'style': 'primary', 'color': '#143E39', 'action': {
                'type': 'uri', 'label': 'ダッシュボードを見る', 'uri': dashboard_url + '?period=' + period}}]}
    alt = f"{title} 申請{counts['submitted']}/{counts['total']} 差異{counts['mismatched']} 未照合{counts['unreconciled']} 双方合意{counts['owner_approved']} 振込記録{counts['company_transfer_recorded']} 着金確認{counts['receipt_confirmed']} ({asof})"
    return {'type': 'flex', 'altText': alt[:400], 'contents': bubble}


def enqueue_summary(db, period, summary_factory: Callable, kind='daily', event_key=None, now_dt=None, config=None):
    config = config or LineConfig.from_env()
    now = utc_time(now_dt)
    if not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])', period) or kind not in ('daily', 'exception'):
        raise LineError('通知対象月・種別が不正です')
    if config.mode == 'off':
        return {'queued': 0, 'skipped': 0, 'mode': 'off'}
    if kind == 'exception' and (not isinstance(event_key, str) or not event_key):
        raise LineError('例外通知には一意のイベントキーが必要です')
    event_key = event_key or now.astimezone(JST).strftime('%Y-%m-%d') + ':' + period
    if len(event_key) > 200:
        raise LineError('イベントキーが長すぎます')
    queued = skipped = 0
    with atomic(db):
        for row in db.execute("SELECT * FROM line_recipients WHERE active=1 AND link_state='verified'").fetchall():
            try:
                _check_scope(db, row['user_id'], row['scope_type'], row['scope_business'])
            except LineError:
                _cancel_queued(db, row['user_id'], 'ACCESS_REVOKED', now)
                skipped += 1
                continue
            summary = summary_factory(db, period, row['scope_type'], row['scope_business'])
            recipient_event_key = event_key
            counts = safe_counts(summary)
            if counts['total'] == 0:
                skipped += 1
                continue
            if kind == 'daily' and counts['complete'] == counts['total'] and counts['incomplete'] == 0:
                # One final notification per scoped recipient/month, even after
                # normal daily monitoring stops. This never marks cases complete.
                recipient_event_key = 'complete:' + period
            if kind == 'exception':
                if not (counts['exceptions'] or counts['mismatched'] or counts['overdue']):
                    skipped += 1
                    continue
                # One hourly exception digest at most; repeated unchanged counts
                # remain deduplicated for that business day. The daily summary is
                # separate and carries ongoing progress even without exceptions.
                recent = db.execute("SELECT 1 FROM line_outbox WHERE recipient_user_id=? AND period=? AND kind='exception' AND created_at>? AND state<>'cancelled'", (row['user_id'], period, stamp(now - timedelta(hours=1)))).fetchone()
                if recent:
                    skipped += 1
                    continue
                issue_keys = {'reconciliation_mismatch', 'open_dispute', 'payment_failed', 'payment_amount_mismatch', 'stale_receipt', 'invalid_completion', 'invalid_approval', 'missing_master', 'unknown_status', 'payment_overdue'}
                issue_counts = {r['key']: r['count'] for r in summary.get('issues', []) if isinstance(r, dict) and r.get('key') in issue_keys and type(r.get('count')) is int and r['count'] >= 0}
                fingerprint = hashlib.sha256(json.dumps({'counts': {key: counts[key] for key in ('exceptions', 'mismatched', 'overdue')}, 'issues': issue_counts}, sort_keys=True).encode()).hexdigest()[:16]
                recipient_event_key = event_key[:180] + ':' + fingerprint
            payload = {'to': row['line_user_id'], 'messages': [make_flex(summary, period, row['scope_type'], row['scope_business'], config.dashboard_url, now)], 'notificationDisabled': False}
            encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            inserted = db.execute('''INSERT OR IGNORE INTO line_outbox(id,recipient_user_id,recipient_revision,line_user_id,kind,period,event_key,payload_json,payload_sha256,retry_key,available_at,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
                (uuid.uuid4().hex, row['user_id'], row['revision'], row['line_user_id'], kind, period, recipient_event_key,
                 encoded, hashlib.sha256(encoded.encode()).hexdigest(), str(uuid.uuid4()), stamp(now), stamp(now)))
            queued += inserted.rowcount
    return {'queued': queued, 'skipped': skipped, 'mode': config.mode}


def list_queue(db, limit=100, user_id=None):
    where, args = ('WHERE recipient_user_id=?', [user_id]) if user_id else ('', [])
    rows = db.execute(f'SELECT * FROM line_outbox {where} ORDER BY created_at DESC,id DESC LIMIT ?', (*args, min(200, max(1, limit)))).fetchall()
    keys = ('id', 'recipient_user_id', 'kind', 'period', 'state', 'attempts', 'created_at', 'finished_at', 'last_http_status', 'last_error_code')
    result = []
    for row in rows:
        item = {key: row[key] for key in keys}
        item['preview'] = json.loads(row['payload_json'])['messages'][0]
        result.append(item)
    return result


def get_status(db, user_id, config=None, now_dt=None):
    _access(db, user_id)
    config = config or LineConfig.from_env()
    now = utc_time(now_dt)
    if config.mode not in ('off', 'dry_run', 'live'):
        raise LineError('LINE配信モードが不正です')
    row = db.execute('SELECT * FROM line_recipients WHERE user_id=?', (user_id,)).fetchone()
    states = {r['state']: r['n'] for r in db.execute('SELECT state,count(*) n FROM line_outbox WHERE recipient_user_id=? GROUP BY state', (user_id,))}
    reserved = db.execute('SELECT count(*) FROM line_budget_reservations WHERE local_month=?', (now.astimezone(JST).strftime('%Y-%m'),)).fetchone()[0]
    return {'mode': config.mode, 'configured': bool(config.channel_token and config.channel_secret), 'live_ready': config.live_ready,
            'own_recipient': _safe_recipient(row), 'delivery_counts': states, 'monthly_budget': config.monthly_budget,
            'monthly_reserved': reserved, 'delivery_note': 'API受付は既読・業務確認を意味しません'}


def http_transport(url, headers, payload):
    import httpx
    response = httpx.post(url, headers=headers, content=payload.encode('utf-8'), timeout=10.0, follow_redirects=False)
    # Response body may contain sensitive data; do not persist or log it.
    return response.status_code


def dispatch(db, config=None, transport=None, now_dt=None, limit=10):
    """One worker batch. Injectable transport; live is gated and never run by HTTP.

    SQLite write lock is held for the final recheck/send/update (<=10s network
    timeout) so a concurrent scope revocation cannot commit before that send.
    Migrate to a production queue/transaction design before exposing the app.
    """
    config = config or LineConfig.from_env()
    now = utc_time(now_dt)
    if config.mode not in ('off', 'dry_run', 'live'):
        raise LineError('LINE配信モードが不正です')
    if config.mode == 'off':
        return {'processed': 0, 'mode': 'off'}
    if config.mode == 'live' and not config.live_ready:
        raise LineError('ライブ送信条件未成立：環境・認証情報・HTTPS・本番移行を確認してください', 409)
    if db.in_transaction:
        raise LineError('配信ワーカーは独立したDB接続で実行してください', 409)
    transport = transport or http_transport
    processed = 0
    worker_id = uuid.uuid4().hex
    for _ in range(min(50, max(0, limit))):
        now = utc_time(now_dt)  # Refresh the clock per item in a real batch.
        with atomic(db):
            item = db.execute("""SELECT * FROM line_outbox WHERE (state IN ('queued','retry') AND available_at<=?)
                OR (state='inflight' AND lease_until<=?) ORDER BY created_at,id LIMIT 1""", (stamp(now), stamp(now))).fetchone()
            if not item:
                break
            db.execute("UPDATE line_outbox SET state='inflight',claimed_by=?,lease_until=? WHERE id=?",
                       (worker_id, stamp(now + timedelta(seconds=60)), item['id']))
        with atomic(db):
            item = db.execute('SELECT * FROM line_outbox WHERE id=?', (item['id'],)).fetchone()
            if item['state'] != 'inflight' or item['claimed_by'] != worker_id:
                continue
            recipient = db.execute('SELECT * FROM line_recipients WHERE user_id=?', (item['recipient_user_id'],)).fetchone()
            failure = None
            if not recipient or not recipient['active'] or recipient['revision'] != item['recipient_revision'] or recipient['line_user_id'] != item['line_user_id']:
                failure = 'RECIPIENT_CHANGED'
            else:
                try:
                    _check_scope(db, recipient['user_id'], recipient['scope_type'], recipient['scope_business'])
                except LineError:
                    failure = 'ACCESS_REVOKED'
            if failure:
                db.execute("UPDATE line_outbox SET state='cancelled',last_error_code=?,finished_at=? WHERE id=?", (failure, stamp(now), item['id']))
                processed += 1
                continue
            if hashlib.sha256(item['payload_json'].encode()).hexdigest() != item['payload_sha256']:
                db.execute("UPDATE line_outbox SET state='failed',last_error_code='PAYLOAD_CHANGED',finished_at=? WHERE id=?", (stamp(now), item['id']))
                processed += 1
                continue
            if now >= datetime.fromisoformat(item['created_at']) + timedelta(hours=24):
                db.execute("UPDATE line_outbox SET state='expired',last_error_code='SUMMARY_TOO_OLD',finished_at=? WHERE id=?", (stamp(now), item['id']))
                processed += 1
                continue
            if item['first_attempt_at'] and now >= datetime.fromisoformat(item['first_attempt_at']) + timedelta(hours=24):
                db.execute("UPDATE line_outbox SET state='expired',last_error_code='RETRY_WINDOW_EXPIRED',finished_at=? WHERE id=?", (stamp(now), item['id']))
                processed += 1
                continue
            if item['attempts'] >= config.max_attempts:
                db.execute("UPDATE line_outbox SET state='failed',last_error_code='MAX_ATTEMPTS',finished_at=? WHERE id=?", (stamp(now), item['id']))
                processed += 1
                continue
            if config.mode == 'dry_run':
                db.execute("UPDATE line_outbox SET state='dry_run',finished_at=? WHERE id=?", (stamp(now), item['id']))
                processed += 1
                continue
            month = now.astimezone(JST).strftime('%Y-%m')
            reserved = db.execute('SELECT 1 FROM line_budget_reservations WHERE queue_id=? AND local_month=?', (item['id'], month)).fetchone()
            used = db.execute('SELECT count(*) FROM line_budget_reservations WHERE local_month=?', (month,)).fetchone()[0]
            if not reserved and used >= config.monthly_budget:
                db.execute("UPDATE line_outbox SET state='budget_blocked',last_error_code='LOCAL_MONTHLY_BUDGET',finished_at=? WHERE id=?", (stamp(now), item['id']))
                processed += 1
                continue
            if not reserved:
                db.execute('INSERT INTO line_budget_reservations VALUES(?,?,?)', (item['id'], month, stamp(now)))
            db.execute('UPDATE line_outbox SET first_attempt_at=COALESCE(first_attempt_at,?),attempts=attempts+1 WHERE id=?', (stamp(now), item['id']))
            # Commit conservative cost reservation before network. An ambiguous crash
            # never releases its budget or changes the original retry key.
        with atomic(db):
            current = db.execute('SELECT * FROM line_outbox WHERE id=?', (item['id'],)).fetchone()
            recipient = db.execute('SELECT * FROM line_recipients WHERE user_id=?', (item['recipient_user_id'],)).fetchone()
            try:
                _check_scope(db, item['recipient_user_id'], recipient['scope_type'], recipient['scope_business'])
                valid = recipient['active'] and recipient['revision'] == item['recipient_revision'] and recipient['line_user_id'] == item['line_user_id']
            except (LineError, TypeError):
                valid = False
            if current['state'] != 'inflight' or current['claimed_by'] != worker_id or not valid:
                db.execute("UPDATE line_outbox SET state='cancelled',last_error_code='ACCESS_CHANGED_BEFORE_SEND',finished_at=? WHERE id=?", (stamp(now), item['id']))
                processed += 1
                continue
            try:
                status = int(transport(PUSH_URL, {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + config.channel_token,
                                                  'X-Line-Retry-Key': item['retry_key']}, item['payload_json']))
            except Exception:
                status = 0  # No exception text: it could contain a bearer token.
            accepted = status in (200, 409)
            retryable = status == 0 or status == 429 or 500 <= status <= 599
            attempts = current['attempts']
            state = 'accepted' if accepted else 'retry' if retryable and attempts < config.max_attempts else 'failed'
            error = None if accepted else 'NETWORK_OR_TIMEOUT' if status == 0 else 'HTTP_' + str(status)
            available = now + timedelta(seconds=min(3600, 30 * (2 ** max(0, attempts - 1))))
            db.execute('UPDATE line_outbox SET state=?,last_http_status=?,last_error_code=?,available_at=?,finished_at=?,lease_until=NULL,claimed_by=NULL WHERE id=?',
                       (state, status or None, error, stamp(available), None if state == 'retry' else stamp(now), item['id']))
            processed += 1
    return {'processed': processed, 'mode': config.mode}
