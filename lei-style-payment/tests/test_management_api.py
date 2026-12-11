"""Ver3.4 API trust boundaries, using synthetic users and signed fake webhooks."""
import base64
import csv
import hashlib
import hmac
import io
import json

import pytest
import server.db as store
from server.external_csv import FIELDS, ExternalCsvError, parse_independent_csv
from test_mvp import env, login, admin_role


def recipient_payload(scope='business'):
    return {'label': 'サンプル監督者', 'scope_type': scope,
            'scope_business': '通信事業' if scope == 'business' else None, 'active': False}


def test_management_auth_and_minimal_view(env):
    assert env.get('/api/management/summary').status_code == 401
    login(env)
    assert env.get('/api/management/summary').status_code == 403
    admin_role(env, 'viewer01')
    session = env.get('/api/session').json()
    assert session['user']['observer_only'] is True
    r = env.get('/api/management/summary?period=2026-12&scope_type=all')
    assert r.status_code == 200
    assert r.headers['cache-control'] == 'no-store'
    data = r.json()
    assert data['scope']['business'] == '通信事業'
    assert data['summary']['not_started'] == 2
    assert data['actions'] == []
    assert 'サンプルスタッフ' not in r.text
    assert 'password_hash' not in r.text and 'planned_net_yen' not in r.text
    assert 'u_staff_a' not in r.text


@pytest.mark.parametrize('method,path', [
    ('get', '/api/cases'), ('get', '/api/meta'), ('get', '/api/notifications'),
    ('get', '/api/cases/nonexistent'), ('get', '/api/cases/nonexistent/statement.pdf'),
    ('get', '/api/evidence/nonexistent'), ('get', '/api/archive?year=2026&format=zip'),
    ('get', '/api/admin/audit'), ('get', '/api/admin/rates'), ('get', '/api/admin/dashboard'),
    ('get', '/api/admin/ledger.csv'), ('get', '/api/admin/sheets-view/monthly.csv'),
    ('get', '/api/owner/line/recipients'), ('get', '/api/owner/line/queue'),
    ('post', '/api/admin/cases/nonexistent/calculate'),
])
def test_viewer_cannot_reach_financial_or_owner_api(env, method, path):
    login(env, 'viewer01')
    assert getattr(env, method)(path).status_code == 403


def test_owner_candidates_exclude_staff_and_line_id(env):
    login(env, 'owner01')
    data = env.get('/api/owner/line/recipients').json()
    ids = {item['id'] for item in data['candidates']}
    assert 'u_viewer' in ids and 'u_staff_a' not in ids
    assert 'password' not in str(data) and 'line_user_id' not in str(data)
    assert env.patch('/api/owner/line/recipients/u_staff_a', json=recipient_payload()).status_code == 403
    assert env.patch('/api/owner/line/recipients/u_viewer', json=recipient_payload('all')).status_code == 403
    assert env.patch('/api/owner/line/recipients/u_viewer', json={**recipient_payload(), 'line_user_id': 'U'+'f'*32}).status_code == 422


def test_owner_settings_require_csrf_and_not_ordinary_admin(env):
    login(env, 'admin01')
    assert env.get('/api/owner/line/recipients').status_code == 403
    assert env.patch('/api/owner/line/recipients/u_viewer', json=recipient_payload()).status_code == 403
    admin_role(env, 'owner01')
    env.headers.pop('x-csrf-token')
    assert env.patch('/api/owner/line/recipients/u_viewer', json=recipient_payload()).status_code == 403


def test_line_binding_activation_queue_and_stop_api(env, monkeypatch):
    from server import line_integration as line
    monkeypatch.setenv('LINE_MODE', 'dry_run')
    monkeypatch.setenv('LINE_CHANNEL_SECRET', 'synthetic-webhook-secret')
    monkeypatch.setattr(line, 'http_transport', lambda *a, **k: pytest.fail('HTTP UI must not send to LINE'))
    login(env, 'owner01')
    assert env.patch('/api/owner/line/recipients/u_viewer', json=recipient_payload()).status_code == 200
    assert env.patch('/api/owner/line/recipients/u_viewer', json={**recipient_payload(), 'active': True}).status_code == 409
    admin_role(env, 'viewer01')
    response = env.post('/api/management/line/link-code', json={'user_id': 'u_owner'})
    assert response.status_code == 200
    code = response.json()['code']
    with store.connect() as db:
        stored = db.execute('SELECT * FROM line_link_codes').fetchone()
        assert stored['user_id'] == 'u_viewer'
        assert stored['code_hash'] != code
    raw = json.dumps({'events': [{'webhookEventId': 'event-api-1', 'type': 'message',
                      'source': {'type': 'user', 'userId': 'U'+'a'*32},
                      'message': {'type': 'text', 'text': '連携 '+code}}]}).encode()
    signature = base64.b64encode(hmac.new(b'synthetic-webhook-secret', raw, hashlib.sha256).digest()).decode()
    assert env.post('/api/integrations/line/webhook', content=raw, headers={'x-line-signature': 'fake'}).status_code == 403
    assert env.post('/api/integrations/line/webhook', content=raw, headers={'x-line-signature': signature}).status_code == 200
    own = env.get('/api/management/line/status').json()
    assert own['own_recipient']['link_state'] == 'pending'
    assert not own['own_recipient']['active'] and 'line_user_id' not in json.dumps(own)
    assert 'monthly_reserved' not in own
    admin_role(env, 'owner01')
    assert env.patch('/api/owner/line/recipients/u_viewer', json={**recipient_payload(), 'active': True}).status_code == 200
    queue = env.post('/api/owner/line/queue', json={'period': '2026-12'}).json()
    assert queue['queued'] == 1
    assert env.post('/api/owner/line/queue', json={'period': '2026-12'}).json()['queued'] == 0
    result = env.get('/api/owner/line/queue').json()
    assert len(result['queue']) == 1
    assert 'U'+'a'*32 not in json.dumps(result)
    assert 'サンプルスタッフ' not in json.dumps(result, ensure_ascii=False)
    assert env.patch('/api/owner/line/recipients/u_viewer', json=recipient_payload()).status_code == 200
    assert env.get('/api/owner/line/queue').json()['queue'][0]['state'] == 'cancelled'


def test_http_never_enqueues_live_or_accepts_arbitrary_scope(env, monkeypatch):
    login(env, 'owner01')
    monkeypatch.setenv('LINE_MODE', 'live')
    assert env.post('/api/owner/line/queue', json={'period': '2026-12'}).status_code == 409
    monkeypatch.setenv('LINE_MODE', 'dry_run')
    assert env.post('/api/owner/line/queue', json={'period': '2026-12', 'to': 'arbitrary'}).status_code == 422
    assert env.post('/api/owner/line/queue', json={'period': '2026-99'}).status_code == 422


def test_role_revocation_applies_to_existing_session(env):
    login(env, 'admin01')
    with store.connect() as db:
        db.execute("INSERT INTO management_access VALUES('u_admin',1,'business','通信事業')")
    assert env.get('/api/cases').status_code == 403
    assert env.get('/api/management/summary?period=2026-12').status_code == 200
    with store.connect() as db:
        db.execute("UPDATE users SET active=0 WHERE id='u_admin'")
    assert env.get('/api/management/summary?period=2026-12').status_code == 401


def test_webhook_missing_config_and_json_tampering(env, monkeypatch):
    monkeypatch.delenv('LINE_CHANNEL_SECRET', raising=False)
    assert env.post('/api/integrations/line/webhook', content=b'{}').status_code == 503
    monkeypatch.setenv('LINE_CHANNEL_SECRET', 'synthetic-secret')
    body = b'{"events":[]}'
    signature = base64.b64encode(hmac.new(b'synthetic-secret', body, hashlib.sha256).digest()).decode()
    assert env.post('/api/integrations/line/webhook', content=body+b' ', headers={'x-line-signature': signature}).status_code == 403
    assert env.post('/api/integrations/line/webhook', content=body, headers={'x-line-signature': signature}).status_code == 200


def test_security_headers_and_local_mode_disclosure(env):
    response = env.get('/')
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert response.headers['x-frame-options'] == 'DENY'
    assert "frame-ancestors 'none'" in response.headers['content-security-policy']
    assert env.get('/health').json()['line_connector'] == 'implemented_not_live_verified'


def test_csv_500_data_rows_limit_is_exact():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(FIELDS)
    for i in range(500):
        writer.writerow([f'staff{i:04d}', '2026-12', '事業A', 1, 0, 0, 100])
    assert len(parse_independent_csv(output.getvalue().encode())) == 500
    writer.writerow(['staff0500', '2026-12', '事業A', 1, 0, 0, 100])
    with pytest.raises(ExternalCsvError, match='500行'):
        parse_independent_csv(output.getvalue().encode())
