"""Ver3.4 API trust boundaries, using synthetic users and signed fake webhooks."""
import csv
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
    ('get', '/api/owner/email/recipients'), ('get', '/api/owner/email/queue'),
    ('post', '/api/me/email/active'),
    ('post', '/api/admin/cases/nonexistent/calculate'),
])
def test_viewer_cannot_reach_financial_or_owner_api(env, method, path):
    login(env, 'viewer01')
    assert getattr(env, method)(path).status_code == 403


def register(c, address):
    r = c.post('/api/me/email', json={'address': address})
    assert r.status_code == 200, r.text
    return r.json()


def verify(c, address):
    code = register(c, address)['demo_code']
    r = c.post('/api/me/email/verify', json={'code': code})
    assert r.status_code == 200, r.text
    return r.json()


def test_owner_candidates_exclude_staff_and_hide_addresses(env):
    login(env, 'viewer01')
    verify(env, 'viewer01@example.com')
    admin_role(env, 'staff01')
    verify(env, 'staff01@example.com')
    admin_role(env, 'owner01')
    data = env.get('/api/owner/email/recipients').json()
    ids = {item['id'] for item in data['candidates']}
    assert 'u_viewer' in ids and 'u_staff_a' not in ids
    text = json.dumps(data, ensure_ascii=False)
    assert 'password' not in text and 'viewer01@example.com' not in text and 'staff01@' not in text
    assert data['recipients'][0]['address_masked'] == 'vi***@example.com'
    assert data['staff'] == {'total': 2, 'registered': 1, 'verified': 1, 'active': 0}
    assert 'サンプルスタッフ' not in text
    assert env.patch('/api/owner/email/recipients/u_staff_a', json=recipient_payload()).status_code == 403
    assert env.patch('/api/owner/email/recipients/u_viewer', json=recipient_payload('all')).status_code == 403
    assert env.patch('/api/owner/email/recipients/u_viewer', json={**recipient_payload(), 'address': 'x@example.com'}).status_code == 422


def test_owner_settings_require_csrf_and_not_ordinary_admin(env):
    login(env, 'admin01')
    assert env.get('/api/owner/email/recipients').status_code == 403
    assert env.patch('/api/owner/email/recipients/u_viewer', json=recipient_payload()).status_code == 403
    admin_role(env, 'owner01')
    env.headers.pop('x-csrf-token')
    assert env.patch('/api/owner/email/recipients/u_viewer', json=recipient_payload()).status_code == 403
    assert env.post('/api/me/email', json={'address': 'owner01@example.com'}).status_code == 403


def test_email_registration_activation_queue_and_stop_api(env, monkeypatch):
    monkeypatch.setenv('EMAIL_MODE', 'dry_run')
    login(env, 'owner01')
    assert env.patch('/api/owner/email/recipients/u_viewer', json=recipient_payload()).status_code == 409
    admin_role(env, 'viewer01')
    issued = register(env, 'viewer01@example.com')
    assert issued['sent'] is False and len(issued['demo_code']) == 6
    with store.connect() as db:
        stored = db.execute('SELECT * FROM email_verify_codes').fetchone()
        assert stored['user_id'] == 'u_viewer' and issued['demo_code'] not in stored['code_hash']
        assert 'viewer01@example.com' not in json.dumps([dict(r) for r in db.execute('SELECT detail_json FROM audits')], ensure_ascii=False)
    wrong = '000000' if issued['demo_code'] != '000000' else '111111'
    assert env.post('/api/me/email/verify', json={'code': wrong}).status_code == 422
    assert env.post('/api/me/email/verify', json={'code': issued['demo_code']}).status_code == 200
    own = env.get('/api/me/email').json()
    assert own['recipient']['verify_state'] == 'verified' and not own['recipient']['active']
    assert own['self_activation'] is False
    assert env.post('/api/me/email/active', json={'active': True}).status_code == 403
    preview = env.get('/api/me/email/preview?period=2026-12').json()
    assert preview['audience'] == 'management' and '通信事業' in preview['subject']
    assert 'サンプルスタッフ' not in preview['body'] and '円' not in preview['body']
    admin_role(env, 'owner01')
    assert env.patch('/api/owner/email/recipients/u_viewer', json={**recipient_payload(), 'active': True}).status_code == 200
    queue = env.post('/api/owner/email/queue', json={'period': '2026-12'}).json()
    assert queue['queued'] == 1 and 'メールは送信しません' in queue['notice']
    assert env.post('/api/owner/email/queue', json={'period': '2026-12'}).json()['queued'] == 0
    result = env.get('/api/owner/email/queue').json()
    assert len(result['queue']) == 1 and result['queue'][0]['to'] == 'vi***@example.com'
    assert 'viewer01@example.com' not in json.dumps(result)
    assert 'サンプルスタッフ' not in json.dumps(result, ensure_ascii=False)
    assert env.patch('/api/owner/email/recipients/u_viewer', json=recipient_payload()).status_code == 200
    assert env.get('/api/owner/email/queue').json()['queue'][0]['state'] == 'cancelled'


def test_staff_email_is_self_service_and_has_no_amounts(env, monkeypatch):
    monkeypatch.setenv('EMAIL_MODE', 'dry_run')
    login(env, 'staff01')
    assert env.post('/api/me/email/active', json={'active': True}).status_code == 409
    assert env.post('/api/me/email', json={'address': 'real.person@gmail.com'}).status_code == 422
    verify(env, 'staff01@example.com')
    assert env.post('/api/me/email/active', json={'active': True}).json()['recipient']['active'] is True
    preview = env.get('/api/me/email/preview?period=2026-12').json()
    assert preview['audience'] == 'staff' and preview['would_send'] is True
    assert '円' not in preview['body'] and '次にやること' in preview['body']
    assert env.get('/api/owner/email/recipients').status_code == 403
    admin_role(env, 'owner01')
    result = env.post('/api/owner/email/queue', json={'period': '2026-12', 'kind': 'staff'}).json()
    assert result['queued'] == 1
    listing = env.get('/api/owner/email/queue').json()
    assert listing['queue'] == [] and listing['staff_counts'] == {'queued': 1}
    assert 'staff01@' not in json.dumps(listing)
    admin_role(env, 'staff01')
    assert env.delete('/api/me/email').status_code == 200
    with store.connect() as db:
        assert db.execute("SELECT state FROM email_outbox").fetchone()['state'] == 'cancelled'


def test_http_never_sends_or_accepts_arbitrary_scope(env, monkeypatch):
    login(env, 'owner01')
    monkeypatch.setenv('EMAIL_MODE', 'live')
    assert env.post('/api/owner/email/queue', json={'period': '2026-12'}).status_code == 409
    monkeypatch.setenv('EMAIL_MODE', 'dry_run')
    assert env.post('/api/owner/email/queue', json={'period': '2026-12', 'to': 'arbitrary@example.com'}).status_code == 422
    assert env.post('/api/owner/email/queue', json={'period': '2026-12', 'kind': 'exception'}).status_code == 422
    assert env.post('/api/owner/email/queue', json={'period': '2026-99'}).status_code == 422


def test_role_revocation_applies_to_existing_session(env):
    login(env, 'admin01')
    with store.connect() as db:
        db.execute("INSERT INTO management_access VALUES('u_admin',1,'business','通信事業')")
    assert env.get('/api/cases').status_code == 403
    assert env.get('/api/management/summary?period=2026-12').status_code == 200
    with store.connect() as db:
        db.execute("UPDATE users SET active=0 WHERE id='u_admin'")
    assert env.get('/api/management/summary?period=2026-12').status_code == 401


def test_security_headers_and_local_mode_disclosure(env):
    response = env.get('/')
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert response.headers['x-frame-options'] == 'DENY'
    assert "frame-ancestors 'none'" in response.headers['content-security-policy']
    health = env.get('/health').json()
    assert health['email_notifications'] == 'dry_run_only' and health['email_delivery'] is False
    assert 'line_connector' not in health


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
