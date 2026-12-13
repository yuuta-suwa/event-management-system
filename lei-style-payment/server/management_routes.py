"""Authenticated management summary and email notification setup. No HTTP-triggered send."""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import db as store
from .management import get_access, get_summary
from . import email_notifications as mail


class RecipientInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    label: str = Field(min_length=1, max_length=80)
    active: bool = False
    scope_type: Literal['all', 'business'] = 'all'
    scope_business: str | None = Field(default=None, max_length=60)


class QueueInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    period: str
    kind: Literal['daily', 'staff'] = 'daily'


class AddressInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    address: str = Field(min_length=3, max_length=254)


class CodeInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    code: str = Field(min_length=6, max_length=6)


class ActiveInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    active: bool


def summary_for_notice(db, period, scope_type, scope_business):
    return get_summary(db, period, {'scope_type': scope_type, 'business': scope_business}, include_actions=False)


def business_options(db, access):
    """Business names selectable in the dashboard scope filter (names only, no counts)."""
    if access['scope_type'] == 'business':
        return [access['business']]
    rows = db.execute('SELECT business FROM rate_rules UNION SELECT business FROM cases ORDER BY 1').fetchall()
    return [r[0] for r in rows if r[0]]


def _mail_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except mail.EmailError as error:
        raise HTTPException(error.status, str(error)) from error


def register_management_routes(app):
    from . import main as m

    @app.get('/api/management/summary')
    def management_summary(period: str | None = None, business: str | None = None, u=Depends(m.auth)):
        period = period or datetime.now(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m')
        with store.connect() as db:
            access = get_access(db, u)
            options = business_options(db, access)
            # Ver3.5 scope filter: may only NARROW the DB-derived scope, never widen it.
            scope = access
            requested = business.strip() if isinstance(business, str) else ''
            if requested:
                if access['scope_type'] == 'business':
                    if requested != access['business']:
                        raise HTTPException(403, '閲覧範囲外の事業です')
                elif requested not in options:
                    raise HTTPException(422, '事業が不正です')
                else:
                    scope = {**access, 'scope_type': 'business', 'business': requested}
            result = get_summary(db, period, scope, include_actions=not access['read_only'])
            result['business_options'] = options
            result['scope_filterable'] = access['scope_type'] == 'all'
            return result

    # --- own email address: every signed-in user, own row only -------------
    @app.get('/api/me/email')
    def own_email(u=Depends(m.auth)):
        with store.connect() as db:
            return _mail_call(mail.get_own, db, u['id'])

    @app.post('/api/me/email')
    def own_email_register(p: AddressInput, u=Depends(m.auth_write)):
        with store.connect() as db:
            return _mail_call(mail.register_address, db, u['id'], p.address)

    @app.post('/api/me/email/verify')
    def own_email_verify(p: CodeInput, u=Depends(m.auth_write)):
        with store.connect() as db:
            return {'recipient': _mail_call(mail.verify_address, db, u['id'], p.code)}

    @app.delete('/api/me/email')
    def own_email_remove(u=Depends(m.auth_write)):
        with store.connect() as db:
            return _mail_call(mail.remove_address, db, u['id'])

    @app.post('/api/me/email/active')
    def own_email_active(p: ActiveInput, u=Depends(m.auth_write)):
        with store.connect() as db:
            return {'recipient': _mail_call(mail.set_staff_active, db, u['id'], p.active)}

    @app.get('/api/me/email/preview')
    def own_email_preview(period: str | None = None, u=Depends(m.auth)):
        period = period or datetime.now(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m')
        m.valid_period(period)
        config = _mail_call(mail.EmailConfig.from_env)
        with store.connect() as db:
            if u['role'] == 'staff':
                message = mail.staff_message(mail.staff_items(db, u['id'], period), period, config.dashboard_url)
                return {'audience': 'staff', 'period': period, 'subject': message['subject'], 'body': message['body'],
                        'would_send': message['actionable'] > 0}
            access = get_access(db, u)
            row = db.execute('SELECT scope_type,scope_business FROM email_recipients WHERE user_id=?', (u['id'],)).fetchone()
            scope_type, business = (row['scope_type'], row['scope_business']) if row else (access['scope_type'], access['business'])
            _mail_call(mail._check_scope, db, u['id'], scope_type, business)
            summary = summary_for_notice(db, period, scope_type, business)
            message = mail.management_message(summary, period, scope_type, business, config.dashboard_url)
            return {'audience': 'management', 'period': period, 'subject': message['subject'], 'body': message['body'],
                    'would_send': message['counts']['total'] > 0}

    # --- owner: management recipients and dry-run queue ---------------------
    @app.get('/api/owner/email/recipients')
    def email_recipients(u=Depends(m.auth)):
        m.owner(u)
        with store.connect() as db:
            candidates = []
            for person in db.execute("SELECT * FROM users WHERE role='admin' AND active=1 ORDER BY full_name"):
                access = get_access(db, dict(person))
                candidates.append({'id': person['id'], 'name': person['full_name'],
                                   'scope_type': access['scope_type'], 'scope_business': access['business'],
                                   'read_only': access['read_only']})
            return {'recipients': mail.list_management_recipients(db), 'candidates': candidates,
                    'staff': mail.staff_overview(db)}

    @app.patch('/api/owner/email/recipients/{user_id}')
    def email_recipient_update(user_id: str, p: RecipientInput, u=Depends(m.auth_write)):
        m.owner(u)
        with store.connect() as db:
            return _mail_call(mail.configure_recipient, db, u['id'], user_id, **p.model_dump())

    @app.get('/api/owner/email/queue')
    def email_queue(period: str | None = None, u=Depends(m.auth)):
        m.owner(u)
        period = period or datetime.now(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m')
        m.valid_period(period)
        with store.connect() as db:
            return {**mail.list_queue(db), 'staff_template': mail.staff_template(period)}

    @app.post('/api/owner/email/queue')
    def email_queue_create(p: QueueInput, u=Depends(m.auth_write)):
        m.owner(u)
        m.valid_period(p.period)
        config = _mail_call(mail.EmailConfig.from_env)
        if config.mode == 'live':
            m.bad(409, 'メールの実送信は未実装です。画面から送信データは作成できません')
        with store.connect() as db:
            result = _mail_call(mail.enqueue, db, p.period, summary_for_notice, kind=p.kind, config=config)
            store.audit(db, u['id'], None, 'email_preview_queued', {'period': p.period, 'kind': p.kind, 'queued': result['queued']})
        return {**result, 'notice': '送信待ちの記録を作成しただけです。この操作からメールは送信しません。'}
