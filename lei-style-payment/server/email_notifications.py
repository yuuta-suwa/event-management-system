"""Email notifications (Ver.3.5 spec change: replaces LINE). Dry-run only.

Scope of this phase: address registration, ownership verification by a short
code, recipient approval and message previews. Nothing here opens a network
connection; there is no SMTP or provider client. Real delivery is a separate
production-migration task that needs its own review.

Two audiences, kept apart:
- management: aggregate counts only (no names, amounts, accounts, evidence).
  Activated by the owner, scope never wider than the user's management access.
- staff: the person's own procedure status and next step only, never amounts.
  The person turns it on after verifying the address.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

JST = ZoneInfo('Asia/Tokyo')
UTC = timezone.utc
CODE_MINUTES = 10
CODE_MAX_ATTEMPTS = 5

EMAIL_SCHEMA = '''
CREATE TABLE IF NOT EXISTS email_recipients(
 user_id TEXT PRIMARY KEY REFERENCES users(id),
 audience TEXT NOT NULL CHECK(audience IN ('management','staff')),
 label TEXT NOT NULL, address TEXT,
 verify_state TEXT NOT NULL DEFAULT 'unverified' CHECK(verify_state IN ('unverified','pending','verified')),
 active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0,1)),
 scope_type TEXT NOT NULL DEFAULT 'all' CHECK(scope_type IN ('all','business')),
 scope_business TEXT, revision INTEGER NOT NULL DEFAULT 1,
 verified_at TEXT, approved_by TEXT REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 CHECK((scope_type='all' AND scope_business IS NULL) OR (scope_type='business' AND length(scope_business)>0)),
 CHECK(active=0 OR verify_state='verified'));
CREATE TABLE IF NOT EXISTS email_verify_codes(
 code_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), address TEXT NOT NULL,
 created_at TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT, attempts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS email_outbox(
 id TEXT PRIMARY KEY, recipient_user_id TEXT NOT NULL REFERENCES users(id),
 recipient_revision INTEGER NOT NULL, address TEXT NOT NULL,
 audience TEXT NOT NULL CHECK(audience IN ('management','staff')),
 kind TEXT NOT NULL CHECK(kind IN ('daily','exception','staff')), period TEXT NOT NULL, event_key TEXT NOT NULL,
 subject TEXT NOT NULL, body TEXT NOT NULL, body_sha256 TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','dry_run','cancelled','failed')),
 created_at TEXT NOT NULL, finished_at TEXT, last_error_code TEXT,
 UNIQUE(recipient_user_id,kind,event_key));
CREATE INDEX IF NOT EXISTS email_outbox_state ON email_outbox(state,created_at);
'''

# Fictional domains only while DEMO_MODE=1 (RFC 2606 / 6761 reserved names).
DEMO_DOMAINS = ('example.com', 'example.net', 'example.org', 'example.jp')
DEMO_SUFFIXES = ('.example', '.invalid', '.test')
ADDRESS_RE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+")


class EmailError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def init_email(db):
    db.executescript(EMAIL_SCHEMA)


def utc_time(value=None):
    value = value or datetime.now(UTC)
    if value.tzinfo is None:
        raise EmailError('Timezone-aware datetime required')
    return value.astimezone(UTC)


def stamp(value):
    return utc_time(value).isoformat(timespec='seconds')


@contextmanager
def atomic(db):
    """Usable within an existing transaction without committing the caller's work."""
    nested = db.in_transaction
    name = 'email_' + secrets.token_hex(6)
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
    # Details never contain an address, a code or message text.
    db.execute('INSERT INTO audits VALUES(?,?,?,?,?,?)',
               (uuid.uuid4().hex, actor, None, action,
                json.dumps(detail, ensure_ascii=False), stamp(utc_time())))


@dataclass(frozen=True)
class EmailConfig:
    mode: str = 'dry_run'
    dashboard_url: str = ''
    monthly_limit: int = 500
    demo_mode: bool = True

    @classmethod
    def from_env(cls):
        try:
            result = cls(os.getenv('EMAIL_MODE', 'dry_run'), os.getenv('EMAIL_DASHBOARD_URL', ''),
                         int(os.getenv('EMAIL_MONTHLY_LIMIT', '500')), os.getenv('DEMO_MODE', '1') == '1')
        except ValueError:
            raise EmailError('メール送信上限の設定が不正です')
        if result.mode not in ('off', 'dry_run', 'live') or not 1 <= result.monthly_limit <= 100000:
            raise EmailError('メール配信設定が不正です')
        return result

    @property
    def live_ready(self):
        # There is no transport in this phase, so live is never ready.
        return False


def _require_not_live(config):
    if config.mode == 'live':
        raise EmailError('メールの実送信は未実装です（本番移行後の別工程）。EMAIL_MODE=dry_runで利用してください', 409)


def normalize_address(value, demo_mode=True):
    if not isinstance(value, str):
        raise EmailError('メールアドレスを入力してください')
    address = value.strip()
    if not address or len(address) > 254 or not ADDRESS_RE.fullmatch(address):
        raise EmailError('メールアドレスの形式が正しくありません')
    local, domain = address.rsplit('@', 1)
    domain = domain.lower()
    if demo_mode and not (domain in DEMO_DOMAINS or domain.endswith(DEMO_SUFFIXES)
                          or any(domain.endswith('.' + d) for d in DEMO_DOMAINS)):
        raise EmailError('デモ環境では架空のアドレス（例：name@example.com）だけ登録できます')
    return local + '@' + domain


def mask_address(address):
    if not address:
        return None
    local, domain = address.rsplit('@', 1)
    return (local[:2] if len(local) > 2 else local[:1]) + '***@' + domain


def _user(db, user_id):
    user = db.execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone()
    if not user or not user['active']:
        raise EmailError('有効な利用者ではありません', 403)
    return user


def _access(db, user_id):
    user = _user(db, user_id)
    if user['role'] != 'admin':
        raise EmailError('管理側の閲覧権限が必要です', 403)
    access = {'scope_type': 'all', 'business': None, 'read_only': 0}
    row = db.execute('SELECT * FROM management_access WHERE user_id=?', (user_id,)).fetchone()
    if row:
        access = dict(row)
    return user, access


def _check_scope(db, user_id, scope_type, business):
    _, allowed = _access(db, user_id)
    if scope_type not in ('all', 'business'):
        raise EmailError('通知対象の範囲が不正です')
    if scope_type == 'all' and business is not None:
        raise EmailError('全体集計の事業指定は空欄にしてください')
    if scope_type == 'business' and (not isinstance(business, str) or not business.strip() or len(business) > 100):
        raise EmailError('担当事業を指定してください')
    if allowed['scope_type'] == 'business' and (scope_type != 'business' or business != allowed['business']):
        raise EmailError('通知範囲が利用者の閲覧権限を超えています', 403)


def _owner(db, actor_id):
    user, access = _access(db, actor_id)
    if not user['owner_flag'] or access.get('read_only', 0) or access.get('scope_type') != 'all':
        raise EmailError('社長権限が必要です', 403)


def _cancel_queued(db, user_id, reason, now):
    db.execute("UPDATE email_outbox SET state='cancelled',last_error_code=?,finished_at=? WHERE recipient_user_id=? AND state='queued'",
               (reason, stamp(now), user_id))


def _safe_recipient(row, full_address=False):
    if row is None:
        return None
    keys = ('user_id', 'audience', 'label', 'verify_state', 'scope_type', 'scope_business', 'revision', 'verified_at', 'updated_at')
    result = {key: row[key] for key in keys}
    result.update(active=bool(row['active']), registered=bool(row['address']),
                  address_masked=mask_address(row['address']))
    if full_address:
        result['address'] = row['address']
    return result


def _default_scope(db, user):
    if user['role'] != 'admin':
        return 'all', None
    row = db.execute('SELECT scope_type,business FROM management_access WHERE user_id=?', (user['id'],)).fetchone()
    if row and row['scope_type'] == 'business':
        return 'business', row['business']
    return 'all', None


def _code_hash(user_id, address, code):
    return hashlib.sha256(f'{user_id}\n{address}\n{code}'.encode()).hexdigest()


# --- self-service (every signed-in user, own row only) -----------------------

def get_own(db, user_id, config=None):
    user = _user(db, user_id)
    config = config or EmailConfig.from_env()
    row = db.execute('SELECT * FROM email_recipients WHERE user_id=?', (user_id,)).fetchone()
    states = {r['state']: r['n'] for r in db.execute('SELECT state,count(*) n FROM email_outbox WHERE recipient_user_id=? GROUP BY state', (user_id,))}
    return {'mode': config.mode, 'live_ready': config.live_ready,
            'audience': 'staff' if user['role'] == 'staff' else 'management',
            'recipient': _safe_recipient(row, full_address=True), 'delivery_counts': states,
            'self_activation': user['role'] == 'staff',
            'delivery_note': '検証環境では送信しません。作成した文面は送信待ち記録（dry_run）として残るだけです。'}


def register_address(db, user_id, address, now_dt=None, config=None):
    """Store an unverified address and issue a short-lived code. Never sends."""
    config = config or EmailConfig.from_env()
    now = utc_time(now_dt)
    if config.mode == 'off':
        raise EmailError('メール通知は停止中です', 409)
    address = normalize_address(address, config.demo_mode)
    code = f'{secrets.randbelow(1000000):06d}'
    expires = now + timedelta(minutes=CODE_MINUTES)
    with atomic(db):
        user = _user(db, user_id)
        audience = 'staff' if user['role'] == 'staff' else 'management'
        row = db.execute('SELECT * FROM email_recipients WHERE user_id=?', (user_id,)).fetchone()
        if row:
            db.execute("UPDATE email_recipients SET address=?,verify_state='pending',active=0,approved_by=NULL,verified_at=NULL,revision=revision+1,updated_at=? WHERE user_id=?",
                       (address, stamp(now), user_id))
            _cancel_queued(db, user_id, 'ADDRESS_CHANGED', now)
        else:
            scope_type, business = _default_scope(db, user)
            db.execute("INSERT INTO email_recipients(user_id,audience,label,address,verify_state,scope_type,scope_business,created_at,updated_at) VALUES(?,?,?,?,'pending',?,?,?,?)",
                       (user_id, audience, user['full_name'][:80], address, scope_type, business, stamp(now), stamp(now)))
        db.execute('UPDATE email_verify_codes SET used_at=? WHERE user_id=? AND used_at IS NULL', (stamp(now), user_id))
        db.execute('INSERT INTO email_verify_codes(code_hash,user_id,address,created_at,expires_at) VALUES(?,?,?,?,?)',
                   (_code_hash(user_id, address, code), user_id, address, stamp(now), stamp(expires)))
        _audit(db, user_id, 'email_address_registered', {'audience': audience, 'expires_at': stamp(expires)})
    result = {'expires_at': stamp(expires), 'sent': False,
              'notice': '確認コードを作成しました。検証環境のためメールは送信していません。'}
    if config.demo_mode:
        # Demo only: no mail leaves the system, so the code is shown on screen.
        result['demo_code'] = code
    return result


def verify_address(db, user_id, code, now_dt=None):
    now = utc_time(now_dt)
    if not isinstance(code, str) or not re.fullmatch(r'\d{6}', code.strip()):
        raise EmailError('6桁の確認コードを入力してください')
    with atomic(db):
        _user(db, user_id)
        row = db.execute('SELECT * FROM email_recipients WHERE user_id=?', (user_id,)).fetchone()
        if not row or row['verify_state'] != 'pending' or not row['address']:
            raise EmailError('確認待ちのメールアドレスがありません', 409)
        pending = db.execute('SELECT * FROM email_verify_codes WHERE user_id=? AND used_at IS NULL AND expires_at>? ORDER BY created_at DESC LIMIT 1',
                             (user_id, stamp(now))).fetchone()
        if not pending or pending['address'] != row['address']:
            raise EmailError('確認コードの有効期限が切れました。もう一度登録してください', 409)
        if pending['attempts'] >= CODE_MAX_ATTEMPTS:
            raise EmailError('確認コードの入力回数が上限に達しました。もう一度登録してください', 429)
        if not secrets.compare_digest(pending['code_hash'], _code_hash(user_id, row['address'], code.strip())):
            db.execute('UPDATE email_verify_codes SET attempts=attempts+1 WHERE code_hash=?', (pending['code_hash'],))
            _audit(db, user_id, 'email_verify_failed', {})
            failed = True
        else:
            db.execute('UPDATE email_verify_codes SET used_at=? WHERE code_hash=?', (stamp(now), pending['code_hash']))
            db.execute("UPDATE email_recipients SET verify_state='verified',verified_at=?,revision=revision+1,updated_at=? WHERE user_id=?",
                       (stamp(now), stamp(now), user_id))
            _audit(db, user_id, 'email_address_verified', {})
            failed = False
    if failed:
        # Raised after commit so the attempt counter is kept.
        raise EmailError('確認コードが違います', 422)
    return _safe_recipient(db.execute('SELECT * FROM email_recipients WHERE user_id=?', (user_id,)).fetchone(), full_address=True)


def remove_address(db, user_id, now_dt=None):
    now = utc_time(now_dt)
    with atomic(db):
        _user(db, user_id)
        row = db.execute('SELECT * FROM email_recipients WHERE user_id=?', (user_id,)).fetchone()
        if row:
            db.execute("UPDATE email_recipients SET address=NULL,verify_state='unverified',active=0,approved_by=NULL,verified_at=NULL,revision=revision+1,updated_at=? WHERE user_id=?",
                       (stamp(now), user_id))
            db.execute('UPDATE email_verify_codes SET used_at=? WHERE user_id=? AND used_at IS NULL', (stamp(now), user_id))
            _cancel_queued(db, user_id, 'ADDRESS_REMOVED', now)
            _audit(db, user_id, 'email_address_removed', {})
    return {'removed': bool(row)}


def set_staff_active(db, user_id, active, now_dt=None):
    now = utc_time(now_dt)
    if type(active) is not bool:
        raise EmailError('有効・無効を指定してください')
    with atomic(db):
        user = _user(db, user_id)
        if user['role'] != 'staff':
            raise EmailError('管理側のメール通知は社長が有効化します', 403)
        row = db.execute('SELECT * FROM email_recipients WHERE user_id=?', (user_id,)).fetchone()
        if active and (not row or row['verify_state'] != 'verified'):
            raise EmailError('メールアドレスの確認後に有効にしてください', 409)
        if row and bool(row['active']) != active:
            db.execute('UPDATE email_recipients SET active=?,revision=revision+1,updated_at=? WHERE user_id=?', (int(active), stamp(now), user_id))
            if not active:
                _cancel_queued(db, user_id, 'TURNED_OFF', now)
            _audit(db, user_id, 'email_staff_toggled', {'active': active})
    return _safe_recipient(db.execute('SELECT * FROM email_recipients WHERE user_id=?', (user_id,)).fetchone(), full_address=True)


# --- owner administration (management recipients only) -----------------------

def list_management_recipients(db):
    rows = db.execute("SELECT * FROM email_recipients WHERE audience='management' ORDER BY label,user_id")
    return [_safe_recipient(row) for row in rows]


def staff_overview(db):
    """Owner sees staff email registration only as counts, never addresses or names."""
    row = db.execute("""SELECT count(*) total,
        sum(CASE WHEN r.address IS NOT NULL THEN 1 ELSE 0 END) registered,
        sum(CASE WHEN r.verify_state='verified' THEN 1 ELSE 0 END) verified,
        sum(CASE WHEN r.active=1 THEN 1 ELSE 0 END) active
        FROM users u LEFT JOIN email_recipients r ON r.user_id=u.id WHERE u.role='staff' AND u.active=1""").fetchone()
    return {key: row[key] or 0 for key in ('total', 'registered', 'verified', 'active')}


def configure_recipient(db, actor_id, user_id, label, scope_type='all', scope_business=None, active=False, now_dt=None):
    now = utc_time(now_dt)
    if not isinstance(label, str) or not label.strip() or len(label) > 80:
        raise EmailError('表示名は1〜80文字です')
    if type(active) is not bool:
        raise EmailError('有効・無効を指定してください')
    with atomic(db):
        _owner(db, actor_id)
        _check_scope(db, user_id, scope_type, scope_business)
        row = db.execute('SELECT * FROM email_recipients WHERE user_id=?', (user_id,)).fetchone()
        if not row or row['audience'] != 'management':
            raise EmailError('本人がメールアドレスを登録してから設定してください', 409)
        if active and row['verify_state'] != 'verified':
            raise EmailError('本人のメールアドレス確認後に有効化してください', 409)
        changed = bool(row['active']) != active or row['scope_type'] != scope_type or row['scope_business'] != scope_business
        db.execute('UPDATE email_recipients SET label=?,scope_type=?,scope_business=?,active=?,approved_by=?,revision=revision+?,updated_at=? WHERE user_id=?',
                   (label.strip(), scope_type, scope_business, int(active), actor_id if active else None,
                    int(changed), stamp(now), user_id))
        if changed:
            _cancel_queued(db, user_id, 'RECIPIENT_CHANGED', now)
        _audit(db, actor_id, 'email_recipient_configured', {'user_id': user_id, 'active': active, 'scope_type': scope_type, 'business': scope_business})
    return _safe_recipient(db.execute('SELECT * FROM email_recipients WHERE user_id=?', (user_id,)).fetchone())


# --- message text ------------------------------------------------------------

COUNT_KEYS = ('total', 'submitted', 'unsubmitted', 'not_started', 'draft', 'returned', 'matched', 'mismatched',
              'unreconciled', 'staff_approved', 'owner_approved', 'accounting_accepted', 'company_transfer_recorded',
              'company_transfer_complete', 'receipt_confirmed', 'complete', 'incomplete', 'exceptions', 'overdue')


def safe_counts(summary):
    raw = summary.get('summary', {})
    return {key: raw[key] if type(raw.get(key)) is int and 0 <= raw[key] <= 10000000 else 0 for key in COUNT_KEYS}


def _safe_url(url, period):
    parsed = urlparse(url or '')
    if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment:
        # Login is always required; the link carries no token or personal identifier.
        return url + '?period=' + period
    return None


def management_message(summary, period, scope_type='all', scope_business=None, dashboard_url='', now_dt=None):
    now = utc_time(now_dt)
    counts = safe_counts(summary)
    completed = counts['total'] > 0 and counts['complete'] == counts['total'] and counts['incomplete'] == 0
    scope = '全体' if scope_type == 'all' else scope_business
    subject = f"【LEI STYLE】{period} {'全件完了' if completed else '報酬管理状況'}（{scope}）"
    asof = now.astimezone(JST).strftime('%m/%d %H:%M JST')
    rows = [
        ('申請済み', f"{counts['submitted']} / {counts['total']}件"),
        ('差異あり / 未照合', f"{counts['mismatched']} / {counts['unreconciled']}件"),
        ('本人確認 / 双方合意', f"{counts['staff_approved']} / {counts['owner_approved']}件"),
        ('会社振込記録 / 全額記録', f"{counts['company_transfer_recorded']} / {counts['company_transfer_complete']}件"),
        ('本人の着金確認', f"{counts['receipt_confirmed']}件"),
        ('要対応 / 期限超過', f"{counts['exceptions']} / {counts['overdue']}件"),
    ]
    link = _safe_url(dashboard_url, period)
    body = '\n'.join([
        'LEI STYLE 報酬管理 集計のお知らせ',
        f'対象月：{period}　範囲：{scope}　集計：{asof}',
        '',
        *[f'・{label}：{value}' for label, value in rows],
        '',
        '振込記録と本人の着金確認は別工程です。最新の状況はログインして確認してください。',
        *([link] if link else []),
        '',
        'このメールは件数の集計だけを含みます。個人名・金額・口座・証憑は記載しません。',
    ])
    return {'subject': subject[:200], 'body': body, 'counts': counts}


STAFF_STATUS = {
    'not_started': ('未作成', '今月の報酬申請を作成してください。'),
    'draft': ('下書き', '稼働日・成果・交通費を入力して申請してください。'),
    'returned': ('差戻し', '差戻しの理由を確認して、修正後に再申請してください。'),
    'staff_pending': ('本人承認待ち', '報酬明細を確認して、内容がよければ承認してください。'),
    'receipt_pending': ('入金確認待ち', '入金を確認したら、アプリで着金確認をしてください。'),
}
STAFF_ACTION_STATES = tuple(STAFF_STATUS)


def staff_items(db, user_id, period):
    rows = db.execute('SELECT business,status FROM cases WHERE user_id=? AND period=? ORDER BY business', (user_id, period)).fetchall()
    if rows:
        return [(r['business'], r['status']) for r in rows]
    has_master = db.execute('SELECT 1 FROM rate_rules WHERE user_id=? LIMIT 1', (user_id,)).fetchone()
    return [(None, 'not_started')] if has_master else []


def staff_message(items, period, dashboard_url=''):
    """Only the person's own status and next step. No amount is ever included."""
    actionable = [(business, status) for business, status in items if status in STAFF_ACTION_STATES]
    subject = f'【LEI STYLE】{period} 報酬申請のお知らせ'
    lines = []
    for business, status in actionable:
        label, todo = STAFF_STATUS[status]
        lines += [f"・{business or '報酬申請'}：{label}", f'　次にやること：{todo}']
    link = _safe_url(dashboard_url, period)
    body = '\n'.join([
        'LEI STYLE 報酬申請のお知らせ',
        f'対象月：{period}',
        '',
        *(lines or ['・いま対応が必要な手続きはありません。']),
        '',
        '金額はメールに記載しません。明細はログインして確認してください。',
        *([link] if link else []),
        '',
        'このメールに返信しても届きません。お問い合わせは管理担当者へ連絡してください。',
    ])
    return {'subject': subject, 'body': body, 'actionable': len(actionable)}


# --- outbox (dry_run records only) --------------------------------------------

def _month_used(db, now):
    start = now.astimezone(JST).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return db.execute("SELECT count(*) FROM email_outbox WHERE state<>'cancelled' AND created_at>=?", (stamp(start),)).fetchone()[0]


def _insert(db, row, kind, period, event_key, message, now):
    body_hash = hashlib.sha256((message['subject'] + '\n' + message['body']).encode()).hexdigest()
    return db.execute('''INSERT OR IGNORE INTO email_outbox(id,recipient_user_id,recipient_revision,address,audience,kind,period,event_key,subject,body,body_sha256,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
        (uuid.uuid4().hex, row['user_id'], row['revision'], row['address'], row['audience'], kind, period,
         event_key, message['subject'], message['body'], body_hash, stamp(now))).rowcount


def enqueue(db, period, summary_factory: Callable, kind='daily', event_key=None, now_dt=None, config=None):
    config = config or EmailConfig.from_env()
    now = utc_time(now_dt)
    if not isinstance(period, str) or not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])', period) or kind not in ('daily', 'exception', 'staff'):
        raise EmailError('通知対象月・種別が不正です')
    if config.mode == 'off':
        return {'queued': 0, 'skipped': 0, 'limited': 0, 'mode': 'off'}
    _require_not_live(config)
    if kind == 'exception' and (not isinstance(event_key, str) or not event_key):
        raise EmailError('例外通知には一意のイベントキーが必要です')
    day_key = now.astimezone(JST).strftime('%Y-%m-%d') + ':' + period
    event_key = event_key or day_key
    if len(event_key) > 200:
        raise EmailError('イベントキーが長すぎます')
    queued = skipped = limited = 0
    audience = 'staff' if kind == 'staff' else 'management'
    with atomic(db):
        used = _month_used(db, now)
        recipients = db.execute("SELECT * FROM email_recipients WHERE audience=? AND active=1 AND verify_state='verified' AND address IS NOT NULL ORDER BY user_id",
                                (audience,)).fetchall()
        for row in recipients:
            if audience == 'management':
                try:
                    _check_scope(db, row['user_id'], row['scope_type'], row['scope_business'])
                except EmailError:
                    _cancel_queued(db, row['user_id'], 'ACCESS_REVOKED', now)
                    skipped += 1
                    continue
                summary = summary_factory(db, period, row['scope_type'], row['scope_business'])
                counts = safe_counts(summary)
                if counts['total'] == 0:
                    skipped += 1
                    continue
                recipient_key = event_key
                if kind == 'daily' and counts['complete'] == counts['total'] and counts['incomplete'] == 0:
                    recipient_key = 'complete:' + period  # one final mail per recipient and month
                if kind == 'exception':
                    if not (counts['exceptions'] or counts['mismatched'] or counts['overdue']):
                        skipped += 1
                        continue
                    recent = db.execute("SELECT 1 FROM email_outbox WHERE recipient_user_id=? AND period=? AND kind='exception' AND created_at>? AND state<>'cancelled'",
                                        (row['user_id'], period, stamp(now - timedelta(hours=1)))).fetchone()
                    if recent:
                        skipped += 1
                        continue
                    fingerprint = hashlib.sha256(json.dumps({k: counts[k] for k in ('exceptions', 'mismatched', 'overdue')}, sort_keys=True).encode()).hexdigest()[:16]
                    recipient_key = event_key[:180] + ':' + fingerprint
                message = management_message(summary, period, row['scope_type'], row['scope_business'], config.dashboard_url, now)
            else:
                user = db.execute('SELECT role,active FROM users WHERE id=?', (row['user_id'],)).fetchone()
                if not user or not user['active'] or user['role'] != 'staff':
                    _cancel_queued(db, row['user_id'], 'ACCESS_REVOKED', now)
                    skipped += 1
                    continue
                items = staff_items(db, row['user_id'], period)
                message = staff_message(items, period, config.dashboard_url)
                if not message['actionable']:
                    skipped += 1  # mail only when the person has something to do
                    continue
                fingerprint = hashlib.sha256(json.dumps(items, ensure_ascii=False).encode()).hexdigest()[:12]
                recipient_key = day_key + ':' + fingerprint
            if used >= config.monthly_limit:
                limited += 1
                continue
            inserted = _insert(db, row, kind, period, recipient_key, message, now)
            queued += inserted
            used += inserted
    return {'queued': queued, 'skipped': skipped, 'limited': limited, 'mode': config.mode}


def dispatch_dry_run(db, config=None, now_dt=None, limit=100):
    """Re-check each queued mail and record it as dry_run. Never opens a connection."""
    config = config or EmailConfig.from_env()
    now = utc_time(now_dt)
    if config.mode == 'off':
        return {'processed': 0, 'mode': 'off'}
    _require_not_live(config)
    processed = 0
    with atomic(db):
        items = db.execute("SELECT * FROM email_outbox WHERE state='queued' ORDER BY created_at,id LIMIT ?", (min(500, max(0, limit)),)).fetchall()
        for item in items:
            recipient = db.execute('SELECT * FROM email_recipients WHERE user_id=?', (item['recipient_user_id'],)).fetchone()
            failure = None
            if (not recipient or not recipient['active'] or recipient['revision'] != item['recipient_revision']
                    or recipient['address'] != item['address'] or recipient['verify_state'] != 'verified'):
                failure = 'RECIPIENT_CHANGED'
            elif item['audience'] == 'management':
                try:
                    _check_scope(db, recipient['user_id'], recipient['scope_type'], recipient['scope_business'])
                except EmailError:
                    failure = 'ACCESS_REVOKED'
            if failure:
                db.execute("UPDATE email_outbox SET state='cancelled',last_error_code=?,finished_at=? WHERE id=?", (failure, stamp(now), item['id']))
            elif hashlib.sha256((item['subject'] + '\n' + item['body']).encode()).hexdigest() != item['body_sha256']:
                db.execute("UPDATE email_outbox SET state='failed',last_error_code='BODY_CHANGED',finished_at=? WHERE id=?", (stamp(now), item['id']))
            else:
                db.execute("UPDATE email_outbox SET state='dry_run',finished_at=? WHERE id=?", (stamp(now), item['id']))
            processed += 1
    return {'processed': processed, 'mode': config.mode}


def list_queue(db, limit=100):
    """Owner view: management mails with their text; staff mails as counts only."""
    rows = db.execute("SELECT * FROM email_outbox WHERE audience='management' ORDER BY created_at DESC,id DESC LIMIT ?",
                      (min(200, max(1, limit)),)).fetchall()
    keys = ('id', 'recipient_user_id', 'kind', 'period', 'state', 'created_at', 'finished_at', 'last_error_code', 'subject', 'body')
    queue = [{**{key: row[key] for key in keys}, 'to': mask_address(row['address'])} for row in rows]
    staff = {r['state']: r['n'] for r in db.execute("SELECT state,count(*) n FROM email_outbox WHERE audience='staff' GROUP BY state")}
    return {'queue': queue, 'staff_counts': staff}


def staff_template(period):
    sample = staff_message([('（本人の事業）', 'staff_pending')], period)
    return {'subject': sample['subject'], 'body': sample['body']}
