"""Ver.3.5 email notifications: dry-run only, fictional addresses, no amounts."""
import ast
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import server.db as store
from server import email_notifications as mail
from server.management_routes import summary_for_notice
from test_mvp import env  # noqa: F401  (pytest fixture import)

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc)
CONFIG = mail.EmailConfig(mode='dry_run', demo_mode=True)


def verified(db, user_id, address, now=NOW):
    code = mail.register_address(db, user_id, address, now_dt=now, config=CONFIG)['demo_code']
    return mail.verify_address(db, user_id, code, now_dt=now)


def test_module_has_no_network_or_mail_client():
    source = (ROOT / 'server' / 'email_notifications.py').read_text()
    imported = {alias.name.split('.')[0] for node in ast.walk(ast.parse(source))
                if isinstance(node, (ast.Import, ast.ImportFrom))
                for alias in (node.names if isinstance(node, ast.Import) else [ast.alias(node.module or '')])}
    assert not imported & {'smtplib', 'httpx', 'requests', 'urllib3', 'socket', 'email', 'aiosmtplib', 'http'}
    assert not (ROOT / 'server' / 'line_integration.py').exists()
    assert not (ROOT / 'scripts' / 'line_worker.py').exists()


@pytest.mark.parametrize('address', ['a@example.com', 'x.y+z@sub.example.org', 'n@demo.test', 'q@example.jp', 'w@foo.invalid'])
def test_demo_accepts_reserved_domains(address):
    assert mail.normalize_address(address, True) == address


@pytest.mark.parametrize('address', ['someone@gmail.com', 'a@example.co', 'bad', 'a@@example.com', 'a@exa mple.com', ' ', 'x@' + 'e' * 260 + '.test'])
def test_demo_rejects_real_or_malformed(address):
    with pytest.raises(mail.EmailError):
        mail.normalize_address(address, True)


def test_mask_never_shows_full_local_part():
    assert mail.mask_address('staff01@example.com') == 'st***@example.com'
    assert mail.mask_address('ab@example.com') == 'a***@example.com'


def test_code_expiry_attempt_limit_and_address_change(env):
    with store.connect() as db:
        issued = mail.register_address(db, 'u_viewer', 'viewer01@example.com', now_dt=NOW, config=CONFIG)
        with pytest.raises(mail.EmailError) as late:
            mail.verify_address(db, 'u_viewer', issued['demo_code'], now_dt=NOW + timedelta(minutes=11))
        assert late.value.status == 409
        issued = mail.register_address(db, 'u_viewer', 'viewer01@example.com', now_dt=NOW, config=CONFIG)
        wrong = '000000' if issued['demo_code'] != '000000' else '111111'
        for _ in range(mail.CODE_MAX_ATTEMPTS):
            with pytest.raises(mail.EmailError):
                mail.verify_address(db, 'u_viewer', wrong, now_dt=NOW)
        with pytest.raises(mail.EmailError) as locked:
            mail.verify_address(db, 'u_viewer', issued['demo_code'], now_dt=NOW)
        assert locked.value.status == 429
        row = verified(db, 'u_viewer', 'viewer01@example.com')
        assert row['verify_state'] == 'verified'
        mail.configure_recipient(db, 'u_owner', 'u_viewer', 'サンプル監督者', 'business', '通信事業', True, now_dt=NOW)
        mail.register_address(db, 'u_viewer', 'other@example.com', now_dt=NOW, config=CONFIG)
        after = db.execute('SELECT * FROM email_recipients WHERE user_id=?', ('u_viewer',)).fetchone()
        assert after['active'] == 0 and after['verify_state'] == 'pending' and after['approved_by'] is None


def test_codes_are_not_shown_outside_demo(env):
    with store.connect() as db:
        result = mail.register_address(db, 'u_viewer', 'viewer01@example.com', now_dt=NOW,
                                       config=mail.EmailConfig(mode='dry_run', demo_mode=False))
    assert 'demo_code' not in result and result['sent'] is False


def test_management_message_is_aggregate_only(env):
    with store.connect() as db:
        summary = summary_for_notice(db, '2026-12', 'all', None)
    message = mail.management_message(summary, '2026-12', 'all', None, 'https://app.example.com/', NOW)
    assert message['subject'].startswith('【LEI STYLE】2026-12')
    assert 'https://app.example.com/?period=2026-12' in message['body']
    assert '円' not in message['body'] and 'サンプルスタッフ' not in message['body']
    leaky = mail.management_message(summary, '2026-12', dashboard_url='https://app.example.com/?token=abc')
    assert 'token' not in leaky['body']


def test_staff_message_lists_next_steps_without_amounts():
    message = mail.staff_message([('通信事業', 'staff_pending'), ('イベント事業', 'complete')], '2026-12')
    assert message['actionable'] == 1
    assert '本人承認待ち' in message['body'] and 'イベント事業' not in message['body']
    assert '円' not in message['body'].replace('金額はメールに記載しません。', '')
    assert mail.staff_message([('通信事業', 'owner_pending')], '2026-12')['actionable'] == 0


def test_enqueue_dedupes_revokes_limits_and_worker_records_dry_run(env):
    with store.connect() as db:
        verified(db, 'u_viewer', 'viewer01@example.com')
        verified(db, 'u_owner', 'owner01@example.com')
        mail.configure_recipient(db, 'u_owner', 'u_viewer', 'サンプル監督者', 'business', '通信事業', True, now_dt=NOW)
        mail.configure_recipient(db, 'u_owner', 'u_owner', 'サンプル社長', 'all', None, True, now_dt=NOW)
        first = mail.enqueue(db, '2026-12', summary_for_notice, now_dt=NOW, config=CONFIG)
        assert first['queued'] == 2
        assert mail.enqueue(db, '2026-12', summary_for_notice, now_dt=NOW, config=CONFIG)['queued'] == 0
        db.execute("UPDATE management_access SET business='イベント事業' WHERE user_id='u_viewer'")
        later = NOW + timedelta(days=1)
        second = mail.enqueue(db, '2026-12', summary_for_notice, now_dt=later, config=CONFIG)
        assert second['queued'] == 1 and second['skipped'] == 1
        limited = mail.enqueue(db, '2026-12', summary_for_notice, now_dt=later + timedelta(days=1),
                               config=mail.EmailConfig(mode='dry_run', monthly_limit=1))
        assert limited['queued'] == 0 and limited['limited'] == 1
        db.execute("UPDATE management_access SET business='通信事業' WHERE user_id='u_viewer'")
        recorded = mail.dispatch_dry_run(db, config=CONFIG, now_dt=later)
        states = [r['state'] for r in db.execute('SELECT state FROM email_outbox ORDER BY created_at')]
    assert recorded['processed'] == 2  # the viewer's mail was already cancelled on revocation
    assert states.count('dry_run') == 2 and states.count('cancelled') == 1


def test_live_and_off_modes_never_produce_mail(env):
    with store.connect() as db:
        with pytest.raises(mail.EmailError) as live:
            mail.enqueue(db, '2026-12', summary_for_notice, config=mail.EmailConfig(mode='live'))
        assert live.value.status == 409
        with pytest.raises(mail.EmailError):
            mail.dispatch_dry_run(db, config=mail.EmailConfig(mode='live'))
        assert mail.enqueue(db, '2026-12', summary_for_notice, config=mail.EmailConfig(mode='off'))['queued'] == 0
        with pytest.raises(mail.EmailError):
            mail.register_address(db, 'u_viewer', 'v@example.com', config=mail.EmailConfig(mode='off'))
    assert mail.EmailConfig(mode='live').live_ready is False


def test_audit_never_stores_address_or_code(env):
    with store.connect() as db:
        code = mail.register_address(db, 'u_viewer', 'viewer01@example.com', now_dt=NOW, config=CONFIG)['demo_code']
        mail.verify_address(db, 'u_viewer', code, now_dt=NOW)
        details = json.dumps([r['detail_json'] for r in db.execute("SELECT detail_json FROM audits WHERE action LIKE 'email_%'")])
    assert 'viewer01@' not in details and code not in details
