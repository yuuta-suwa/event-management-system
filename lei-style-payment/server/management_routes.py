"""Authenticated management summary and LINE setup. No HTTP-triggered live send."""
from __future__ import annotations

import os
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from . import db as store
from .management import get_access, get_summary
from . import line_integration as line


class RecipientInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    label: str = Field(min_length=1, max_length=80)
    active: bool = False
    scope_type: Literal['all', 'business'] = 'all'
    scope_business: str | None = Field(default=None, max_length=60)


class QueueInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    period: str
    kind: Literal['daily'] = 'daily'


def summary_for_line(db, period, scope_type, scope_business):
    return get_summary(db, period, {'scope_type': scope_type, 'business': scope_business}, include_actions=False)


def business_options(db, access):
    """Business names selectable in the dashboard scope filter (names only, no counts)."""
    if access['scope_type'] == 'business':
        return [access['business']]
    rows = db.execute('SELECT business FROM rate_rules UNION SELECT business FROM cases ORDER BY 1').fetchall()
    return [r[0] for r in rows if r[0]]


def _line_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except line.LineError as error:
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

    @app.get('/api/management/line/status')
    def own_line_status(u=Depends(m.auth)):
        with store.connect() as db:
            get_access(db, u)
            status = _line_call(line.get_status, db, u['id'])
        # Aggregate account-wide budget is operational information for the owner.
        if not u.get('owner_flag'):
            status.pop('monthly_reserved', None)
            status.pop('monthly_budget', None)
        return status

    @app.post('/api/management/line/link-code')
    def line_link_code(u=Depends(m.auth_write)):
        with store.connect() as db:
            get_access(db, u)
            return _line_call(line.create_link_code, db, u['id'])

    @app.get('/api/owner/line/recipients')
    def line_recipients(u=Depends(m.auth)):
        m.owner(u)
        with store.connect() as db:
            candidates = []
            for person in db.execute("SELECT * FROM users WHERE role='admin' AND active=1 ORDER BY full_name"):
                access = get_access(db, dict(person))
                candidates.append({'id': person['id'], 'name': person['full_name'],
                                   'scope_type': access['scope_type'], 'scope_business': access['business'],
                                   'read_only': access['read_only']})
            return {'recipients': line.list_recipients(db), 'candidates': candidates}

    @app.patch('/api/owner/line/recipients/{user_id}')
    def line_recipient_update(user_id: str, p: RecipientInput, u=Depends(m.auth_write)):
        m.owner(u)
        with store.connect() as db:
            return _line_call(line.configure_recipient, db, u['id'], user_id, **p.model_dump())

    @app.get('/api/owner/line/queue')
    def line_queue(u=Depends(m.auth)):
        m.owner(u)
        with store.connect() as db:
            return {'queue': line.list_queue(db)}

    @app.post('/api/owner/line/queue')
    def line_queue_preview(p: QueueInput, u=Depends(m.auth_write)):
        m.owner(u)
        m.valid_period(p.period)
        config = _line_call(line.LineConfig.from_env)
        if config.mode == 'live':
            m.bad(409, '実配信モードでは画面から通知を作成できません。配信ワーカーを使用してください')
        with store.connect() as db:
            result = _line_call(line.enqueue_summary, db, p.period, summary_for_line, kind=p.kind, config=config)
            store.audit(db, u['id'], None, 'line_preview_queued', {'period': p.period, 'queued': result['queued']})
        return {**result, 'notice': '通知データの作成のみです。この操作からLINEへ送信しません。'}

    @app.post('/api/integrations/line/webhook')
    async def line_webhook(req: Request):
        # Webhooks use the LINE signature, never the browser session/CSRF cookie.
        secret = os.getenv('LINE_CHANNEL_SECRET', '')
        if not secret:
            m.bad(503, 'LINE Webhookは未設定です')
        raw = bytearray()
        async for chunk in req.stream():
            raw.extend(chunk)
            if len(raw) > 1024 * 1024:
                m.bad(413, 'Webhookが大きすぎます')
        with store.connect() as db:
            _line_call(line.process_webhook, db, bytes(raw), req.headers.get('x-line-signature', ''), secret)
        return {'ok': True}
