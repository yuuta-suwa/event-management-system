"""Offline LINE integration tests: no real network, credentials or recipients."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from server.db import SCHEMA
from server.line_integration import (
    LineConfig, LineError, init_line, configure_recipient, create_link_code,
    process_webhook, enqueue_summary, dispatch, list_queue, list_recipients,
    get_status, make_flex,
)

NOW = datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc)  # 09:00 JST
SECRET = 'synthetic-webhook-secret'
LINE_A = 'U' + 'a' * 32
LINE_B = 'U' + 'b' * 32


@pytest.fixture
def db(tmp_path):
    conn = sqlite3.connect(tmp_path / 'line-test.sqlite3', isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    conn.executescript(SCHEMA)
    conn.execute("CREATE TABLE management_access(user_id TEXT PRIMARY KEY REFERENCES users(id),read_only INTEGER NOT NULL DEFAULT 0,scope_type TEXT NOT NULL,business TEXT)")
    for user, role, owner in [('owner', 'admin', 1), ('manager', 'admin', 0), ('mentor', 'admin', 0), ('staff', 'staff', 0)]:
        conn.execute('INSERT INTO users VALUES(?,?,?,?,?,?,1)', (user, user, user, role, owner, 'NOT-A-REAL-PASSWORD'))
    init_line(conn)
    yield conn
    conn.close()


def body(code, event_id='event_0000000001', line_id=LINE_A, source_type='user', kind='message'):
    return json.dumps({'events': [{'webhookEventId': event_id, 'type': kind,
                                  'source': {'type': source_type, 'userId': line_id},
                                  'message': {'type': 'text', 'text': '連携 ' + code}}]}, ensure_ascii=False).encode()


def signed(raw):
    return base64.b64encode(hmac.new(SECRET.encode(), raw, hashlib.sha256).digest()).decode()


def linked(db, user='manager', line_id=LINE_A, scope_type='all', business=None):
    configure_recipient(db, 'owner', user, user, scope_type, business, False, NOW)
    code = create_link_code(db, user, NOW)['code']
    raw = body(code, 'event_register_' + user, line_id)
    assert process_webhook(db, raw, signed(raw), SECRET, NOW)['linked'] == 1
    configure_recipient(db, 'owner', user, user, scope_type, business, True, NOW)


def summary(db, period, st, business):
    return {'summary': {'total': 20, 'submitted': 17, 'mismatched': 1, 'unreconciled': 2,
                        'staff_approved': 12, 'owner_approved': 10, 'company_transfer_recorded': 8,
                        'company_transfer_complete': 7, 'receipt_confirmed': 6, 'exceptions': 3, 'overdue': 1},
            'individual': {'name': 'DO_NOT_LEAK_PERSON', 'bank': 'DO_NOT_LEAK_BANK', 'amount': 999999999}}


def live(**kwargs):
    return replace(LineConfig(mode='live', channel_token='synthetic-token', channel_secret=SECRET,
                              dashboard_url='https://payments.example.test/dashboard', enable_live=True,
                              demo_mode=False), **kwargs)


def queue(db, day=NOW, config=None):
    return enqueue_summary(db, '2026-12', summary, now_dt=day, config=config or LineConfig())


def test_pre_enrollment_admin_and_owner_authorization(db):
    with pytest.raises(LineError) as error:
        create_link_code(db, 'manager', NOW)
    assert error.value.status == 409
    with pytest.raises(LineError):
        configure_recipient(db, 'manager', 'mentor', 'mentor')
    with pytest.raises(LineError):
        configure_recipient(db, 'owner', 'staff', 'staff')
    with pytest.raises(LineError):
        configure_recipient(db, 'owner', 'manager', 'manager', active=True)


def test_code_is_hashed_single_use_short_lived_and_requires_activation(db):
    configure_recipient(db, 'owner', 'manager', 'manager')
    issued = create_link_code(db, 'manager', NOW)
    assert issued['code'] not in str(db.execute('SELECT * FROM line_link_codes').fetchall())
    raw = body(issued['code'])
    assert process_webhook(db, raw, signed(raw), SECRET, NOW)['linked'] == 1
    recipient = list_recipients(db)[0]
    assert recipient['link_state'] == 'pending' and recipient['active'] is False
    assert 'line_user_id' not in recipient
    assert queue(db)['queued'] == 0
    repeat = body(issued['code'], 'event_0000000002')
    assert process_webhook(db, repeat, signed(repeat), SECRET, NOW)['linked'] == 0
    assert db.execute("SELECT role,owner_flag FROM users WHERE id='manager'").fetchone()[:] == ('admin', 0)


def test_expired_and_replaced_code_are_rejected(db):
    configure_recipient(db, 'owner', 'manager', 'manager')
    old = create_link_code(db, 'manager', NOW)['code']
    newer = create_link_code(db, 'manager', NOW)['code']
    for code, when, event in [(old, NOW, 'event_old_000000'), (newer, NOW + timedelta(minutes=10), 'event_new_000000')]:
        raw = body(code, event)
        assert process_webhook(db, raw, signed(raw), SECRET, when)['linked'] == 0


def test_webhook_rejects_tampering_unsigned_and_groups_and_dedupes(db):
    configure_recipient(db, 'owner', 'manager', 'manager')
    code = create_link_code(db, 'manager', NOW)['code']
    raw = body(code)
    with pytest.raises(LineError):
        process_webhook(db, raw + b' ', signed(raw), SECRET, NOW)
    with pytest.raises(LineError):
        process_webhook(db, raw, '', SECRET, NOW)
    group = body(code, 'event_group_000000', source_type='group')
    assert process_webhook(db, group, signed(group), SECRET, NOW)['linked'] == 0
    assert process_webhook(db, raw, signed(raw), SECRET, NOW)['linked'] == 1
    assert process_webhook(db, raw, signed(raw), SECRET, NOW)['duplicates'] == 1


def test_same_line_cannot_be_linked_to_two_app_users(db):
    linked(db)
    configure_recipient(db, 'owner', 'mentor', 'mentor')
    code = create_link_code(db, 'mentor', NOW)['code']
    raw = body(code, 'event_second_000000', LINE_A)
    assert process_webhook(db, raw, signed(raw), SECRET, NOW)['linked'] == 0


def test_scope_clamped_and_revocation_cancels_pending(db):
    db.execute("INSERT INTO management_access VALUES('manager',1,'business','通信事業')")
    with pytest.raises(LineError):
        configure_recipient(db, 'owner', 'manager', 'manager', 'all')
    linked(db, scope_type='business', business='通信事業')
    queue(db)
    db.execute("UPDATE management_access SET business='教育事業' WHERE user_id='manager'")
    calls = []
    dispatch(db, live(), lambda *args: calls.append(args) or 200, NOW)
    assert not calls
    assert list_queue(db)[0]['state'] == 'cancelled'


def test_unfollow_and_owner_disable_cancel_queue(db):
    linked(db)
    queue(db)
    raw = body('', 'event_unfollow_0000', kind='unfollow')
    process_webhook(db, raw, signed(raw), SECRET, NOW)
    assert list_queue(db)[0]['state'] == 'cancelled'
    assert list_recipients(db)[0]['active'] is False


def test_daily_jst_dedupe_and_scoped_callback(db):
    linked(db)
    first = queue(db, NOW - timedelta(hours=9))  # 00:00 JST same day
    assert first['queued'] == 1 and queue(db)['queued'] == 0
    assert queue(db, NOW + timedelta(days=1))['queued'] == 1
    seen = []
    def scoped(conn, period, st, business):
        seen.append((period, st, business))
        return summary(conn, period, st, business)
    enqueue_summary(db, '2026-11', scoped, now_dt=NOW, config=LineConfig())
    assert seen == [('2026-11', 'all', None)]


def test_safe_flex_has_no_individual_data_and_correct_payment_stages(db):
    card = make_flex(summary(None, '', '', ''), '2026-12', dashboard_url='https://payments.example.test/dashboard', now_dt=NOW)
    encoded = json.dumps(card, ensure_ascii=False)
    assert 'DO_NOT_LEAK' not in encoded and '999999999' not in encoded
    assert '本人の着金確認' in encoded and '会社振込記録' in encoded and '未照合' in encoded
    assert 'https://payments.example.test/dashboard?period=2026-12' in encoded
    assert len(card['altText']) <= 400
    assert 'footer' not in make_flex({}, '2026-12', dashboard_url='https://payments.example.test/?token=secret')['contents']


def test_dry_run_is_default_and_never_calls_network_or_consumes_budget(db, monkeypatch):
    monkeypatch.delenv('LINE_MODE', raising=False)
    assert LineConfig.from_env().mode == 'dry_run'
    linked(db)
    queue(db)
    def forbidden(*args):
        pytest.fail('Network must never be called in dry_run')
    dispatch(db, LineConfig(), forbidden, NOW)
    assert list_queue(db)[0]['state'] == 'dry_run'
    assert db.execute('SELECT count(*) FROM line_budget_reservations').fetchone()[0] == 0


def test_live_guard_requires_all_conditions_and_blocks_demo(db):
    for invalid in [LineConfig(mode='live'), live(enable_live=False), live(demo_mode=True), live(dashboard_url='http://insecure.test'), live(channel_token='')]:
        with pytest.raises(LineError):
            dispatch(db, invalid, lambda *args: pytest.fail('Must not send'), NOW)
    assert 'synthetic-token' not in repr(live())


def test_retry_uses_exact_payload_and_uuid_key_and_409_is_accepted(db):
    linked(db)
    queue(db, config=live())
    calls = []
    def fail_once(url, headers, payload):
        calls.append((url, headers, payload))
        return 503 if len(calls) == 1 else 409
    dispatch(db, live(), fail_once, NOW)
    assert list_queue(db)[0]['state'] == 'retry'
    dispatch(db, live(), fail_once, NOW + timedelta(seconds=31))
    assert list_queue(db)[0]['state'] == 'accepted'
    assert calls[0] == calls[1]
    import uuid
    uuid.UUID(calls[0][1]['X-Line-Retry-Key'])
    assert db.execute('SELECT count(*) FROM line_budget_reservations').fetchone()[0] == 1


@pytest.mark.parametrize('status,expected', [(400, 'failed'), (401, 'failed'), (429, 'retry'), (500, 'retry'), (200, 'accepted')])
def test_http_outcomes_and_acceptance_not_receipt(db, status, expected):
    linked(db)
    queue(db)
    dispatch(db, live(), lambda *args: status, NOW)
    assert list_queue(db)[0]['state'] == expected
    assert db.execute('SELECT count(*) FROM receipts').fetchone()[0] == 0


def test_timeout_exception_secrets_are_not_logged(db):
    linked(db)
    queue(db)
    def timeout(*args):
        raise RuntimeError('synthetic-token MUST NOT LEAK')
    dispatch(db, live(), timeout, NOW)
    row = list_queue(db)[0]
    assert row['last_error_code'] == 'NETWORK_OR_TIMEOUT'
    assert 'MUST NOT LEAK' not in str(row)


def test_retry_window_and_attempt_limit(db):
    linked(db)
    queue(db)
    dispatch(db, live(), lambda *args: 503, NOW)
    dispatch(db, live(), lambda *args: pytest.fail('Expired retry must stop'), NOW + timedelta(hours=24))
    assert list_queue(db)[0]['state'] == 'expired'
    queue(db, NOW + timedelta(days=2))
    dispatch(db, live(max_attempts=1), lambda *args: 503, NOW + timedelta(days=2))
    assert list_queue(db)[0]['state'] == 'failed'


def test_local_budget_fails_closed_before_extra_send(db):
    linked(db)
    linked(db, 'mentor', LINE_B)
    queue(db)
    calls = []
    dispatch(db, live(monthly_budget=1), lambda *args: calls.append(args) or 200, NOW)
    assert len(calls) == 1
    assert sorted(x['state'] for x in list_queue(db)) == ['accepted', 'budget_blocked']


def test_payload_tampering_is_blocked_and_status_does_not_leak_ids(db):
    linked(db)
    queue(db)
    db.execute("UPDATE line_outbox SET payload_json=payload_json || ' '")
    dispatch(db, live(), lambda *args: pytest.fail('Must not send changed payload'), NOW)
    assert list_queue(db)[0]['last_error_code'] == 'PAYLOAD_CHANGED'
    status = get_status(db, 'manager', live(), NOW)
    assert LINE_A not in json.dumps(status)


def test_expired_worker_lease_reuses_same_retry_key(db):
    linked(db)
    queue(db)
    before = db.execute('SELECT retry_key FROM line_outbox').fetchone()[0]
    db.execute("UPDATE line_outbox SET state='inflight',claimed_by='crashed-worker',lease_until=?,first_attempt_at=?,attempts=1",
               ((NOW - timedelta(seconds=1)).isoformat(), (NOW - timedelta(minutes=1)).isoformat()))
    calls = []
    dispatch(db, live(), lambda *args: calls.append(args) or 409, NOW)
    assert calls[0][1]['X-Line-Retry-Key'] == before
    assert list_queue(db)[0]['state'] == 'accepted'


def test_exception_coalescing_and_unchanged_counts_dedupe(db):
    linked(db)
    result = enqueue_summary(db, '2026-12', summary, 'exception', 'event:2026-12-09', NOW, LineConfig())
    assert result['queued'] == 1
    assert enqueue_summary(db, '2026-12', summary, 'exception', 'event:2026-12-09', NOW + timedelta(minutes=30), LineConfig())['queued'] == 0
    assert enqueue_summary(db, '2026-12', summary, 'exception', 'event:2026-12-09', NOW + timedelta(hours=2), LineConfig())['queued'] == 0
    def healthy(*args):
        return {'summary': {'total': 20, 'mismatched': 0, 'overdue': 0}}
    assert enqueue_summary(db, '2026-12', healthy, 'exception', 'other', NOW + timedelta(hours=3), LineConfig())['queued'] == 0


def test_scheduled_period_selection_keeps_old_unfinished_months(db):
    from scripts.line_worker import scheduled_periods
    db.execute("INSERT INTO cases(id,user_id,business,period,status,created_at,updated_at) VALUES('old','staff','通信事業','2026-10','receipt_pending',?,?)", (NOW.isoformat(), NOW.isoformat()))
    db.execute("INSERT INTO cases(id,user_id,business,period,status,created_at,updated_at) VALUES('done','staff','通信事業','2026-09','complete',?,?)", (NOW.isoformat(), NOW.isoformat()))
    # Stored 'complete' labels must also be rechecked for later reversals/disputes.
    assert scheduled_periods(db, NOW) == ['2026-09', '2026-10']
    closing = datetime(2026, 12, 28, 0, tzinfo=timezone.utc)
    assert scheduled_periods(db, closing) == ['2026-09', '2026-10', '2026-12']
    next_month = datetime(2027, 1, 2, 0, tzinfo=timezone.utc)
    assert scheduled_periods(db, next_month) == ['2026-09', '2026-10', '2026-12']


def test_two_workers_cannot_send_the_same_queue_item(db):
    import threading
    import time
    linked(db)
    queue(db)
    filename = db.execute('PRAGMA database_list').fetchone()[2]
    barrier = threading.Barrier(2)
    calls, errors = [], []
    def transport(*args):
        calls.append(args)
        time.sleep(0.02)
        return 200
    def worker():
        connection = sqlite3.connect(filename, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            barrier.wait(timeout=3)
            dispatch(connection, live(), transport, NOW)
        except BaseException as exc:
            errors.append(type(exc).__name__)
        finally:
            connection.close()
    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert not errors and all(not thread.is_alive() for thread in threads)
    assert len(calls) == 1 and list_queue(db)[0]['state'] == 'accepted'


def test_scheduler_daily_after_9_jst_and_dedupe(db, monkeypatch):
    import scripts.line_worker as worker
    linked(db)
    db.execute("INSERT INTO cases(id,user_id,business,period,status,created_at,updated_at) VALUES('current','staff','通信事業','2026-12','submitted',?,?)", (NOW.isoformat(), NOW.isoformat()))
    monkeypatch.setattr(worker, 'summary_factory', lambda *args: {'summary': {'total': 1, 'incomplete': 1, 'submitted': 1}})
    assert worker.run_scheduled(db, LineConfig(), NOW - timedelta(minutes=1))['queued'] == 0
    assert worker.run_scheduled(db, LineConfig(), NOW)['queued'] == 1
    assert worker.run_scheduled(db, LineConfig(), NOW + timedelta(minutes=5))['queued'] == 0
    assert list_queue(db)[0]['state'] == 'dry_run'


def test_unattempted_24h_old_summary_expires_without_sending(db):
    linked(db)
    queue(db)
    dispatch(db, live(), lambda *args: pytest.fail('Old snapshot cannot be sent'), NOW + timedelta(hours=24))
    assert list_queue(db)[0]['state'] == 'expired'
    assert list_queue(db)[0]['last_error_code'] == 'SUMMARY_TOO_OLD'


def test_month_crossing_retry_reserves_in_both_months_and_stops_extra(db):
    linked(db)
    late = datetime(2026, 12, 31, 14, 59, tzinfo=timezone.utc)
    queue(db, late)
    dispatch(db, live(monthly_budget=1), lambda *args: 429, late)
    january = late + timedelta(minutes=2)
    dispatch(db, live(monthly_budget=1), lambda *args: 200, january)
    months = [row[0] for row in db.execute('SELECT local_month FROM line_budget_reservations ORDER BY local_month')]
    assert months == ['2026-12', '2027-01']
    queue(db, january)
    calls = []
    dispatch(db, live(monthly_budget=1), lambda *args: calls.append(args) or 200, january)
    assert calls == []
    assert list_queue(db)[0]['state'] == 'budget_blocked'


def test_final_completion_is_sent_once_then_daily_stops(db, monkeypatch):
    import scripts.line_worker as worker
    linked(db)
    db.execute("INSERT INTO cases(id,user_id,business,period,status,created_at,updated_at) VALUES('current','staff','通信事業','2026-12','complete',?,?)", (NOW.isoformat(), NOW.isoformat()))
    monkeypatch.setattr(worker, 'summary_factory', lambda *args: {'summary': {'total': 1, 'complete': 1, 'incomplete': 0, 'receipt_confirmed': 1}})
    assert worker.run_scheduled(db, LineConfig(), NOW)['queued'] == 1
    assert '全件完了' in list_queue(db)[0]['preview']['altText']
    assert worker.run_scheduled(db, LineConfig(), NOW + timedelta(minutes=5))['queued'] == 0
    assert worker.run_scheduled(db, LineConfig(), NOW + timedelta(days=1))['queued'] == 0


def test_open_receipt_dispute_triggers_exception_even_without_recon_mismatch(db):
    linked(db)
    def receipt_issue(*args):
        return {'summary': {'total': 1, 'exceptions': 1, 'mismatched': 0, 'overdue': 0},
                'issues': [{'key': 'open_dispute', 'count': 1}]}
    assert enqueue_summary(db, '2026-12', receipt_issue, 'exception', 'receipt_issue', NOW, LineConfig())['queued'] == 1
