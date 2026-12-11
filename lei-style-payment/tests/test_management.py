"""Ver3.4 aggregate privacy, denominator and false-completion regressions.

Fixtures are synthetic records with explicit accounting evidence. These tests
prove application mechanics, not accounting policy or actual bank receipt.
"""
import hashlib
import json
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

import server.db as store
from server.management import get_access, get_summary, init_management, normalize_scope

PERIOD = '2026-12'
STAMP = '2026-12-09T09:00:00+00:00'


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv('DEMO_MODE', '1')
    monkeypatch.setattr(store, 'DB_PATH', tmp_path / 'management.sqlite3')
    store.init_db()
    conn = store.connect()
    init_management(conn, seed_demo=True)
    yield conn
    conn.close()


def case(db, uid='u_staff_a', business='通信事業', status='draft', cid='case_a'):
    db.execute('INSERT INTO cases(id,user_id,business,period,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)',
               (cid, uid, business, PERIOD, status, STAMP, STAMP))
    return cid


def confirmed(db, cid='case_a'):
    case(db, status='confirmed', cid=cid)
    db.execute("UPDATE cases SET revision=2,calc_hash='hash',planned_net_yen=30000,reconciliation_status='matched',reconciliation_source='source',accounting_accepted_at=?,staff_approved_revision=2,owner_approved_revision=2,confirmed_at=? WHERE id=?",
               (STAMP, STAMP, cid))
    db.execute('INSERT INTO external_checks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
               ('check_'+cid, cid, 2, 'hash', 'source', 'numbers_csv', 2, 0, 0, 30000, '{}', 1, 'u_admin', STAMP))
    return cid


def payment(db, cid, event='transfer', amount=30000, pid='pay_a'):
    db.execute('INSERT INTO payment_events VALUES(?,?,?,?,?,?,?,?)',
               (pid, cid, event, amount, '2026-12-10', 'REF_'+pid, 'u_admin', STAMP))


def receipt(db, cid, amount=30000):
    rows = db.execute('SELECT id,event_type,amount_yen FROM payment_events WHERE case_id=? ORDER BY created_at,id', (cid,)).fetchall()
    revision = hashlib.sha256('|'.join(f"{r['id']}:{r['event_type']}:{r['amount_yen']}" for r in rows).encode()).hexdigest()
    db.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?,?,?)',
               ('receipt_'+cid, cid, 'u_staff_a', amount, '2026-12-10', revision, 1, STAMP))
    db.execute("UPDATE cases SET status='complete' WHERE id=?", (cid,))


def summary(db, **kwargs):
    return get_summary(db, PERIOD, on='2026-12-15', **kwargs)


def test_missing_cases_are_in_denominator_and_not_verified(db):
    data = summary(db)
    assert data['population']['expected_cases'] == 2
    assert data['population']['people'] == 2
    assert data['summary']['not_started'] == 2
    assert data['summary']['unsubmitted'] == 2
    assert data['summary']['unreconciled'] == 2
    assert data['summary']['matched'] == data['summary']['complete'] == 0
    assert data['summary']['exceptions'] == 0


def test_multi_business_case_count_is_distinct_from_people(db):
    db.execute('INSERT INTO rate_rules VALUES(?,?,?,?,?,?,?,?,?,?,?)',
               ('rate_extra', 'u_staff_a', '教育事業', 15000, 0, None, None, '15', 1, '2026-12-01', None))
    db.execute('INSERT INTO rate_rules VALUES(?,?,?,?,?,?,?,?,?,?,?)',
               ('rate_revision', 'u_staff_a', '通信事業', 16000, 0, None, None, '15', 2, '2026-12-15', None))
    data = summary(db)
    assert data['population']['expected_cases'] == 3
    assert data['population']['people'] == 2
    assert data['summary']['total'] == 3


def test_submission_counts_distinguish_draft_and_returned(db):
    case(db, status='draft')
    case(db, uid='u_staff_b', status='returned', cid='case_b')
    data = summary(db)
    assert data['summary']['draft'] == data['summary']['returned'] == 1
    assert data['summary']['submitted'] == 0
    assert data['summary']['unsubmitted'] == 2
    db.execute("UPDATE cases SET status='submitted' WHERE id='case_a'")
    assert summary(db)['summary']['submitted'] == 1


def test_scoped_summary_has_no_names_ids_or_amounts_even_when_readonly_actions_requested(db):
    case(db)
    data = summary(db, scope={'scope_type': 'business', 'business': '通信事業', 'read_only': True}, include_actions=True)
    encoded = json.dumps(data, ensure_ascii=False)
    assert data['actions'] == []
    assert 'サンプルスタッフA' not in encoded
    assert 'case_a' not in encoded
    assert 'planned_net_yen' not in encoded
    assert summary(db, scope={'scope_type': 'business', 'business': '存在しない事業'})['summary']['total'] == 0
    visible = summary(db, include_actions=True)
    assert visible['actions'][0]['person_name']
    assert 'amount_yen' not in json.dumps(visible)


@pytest.mark.parametrize('value', [{'scope_type': 'all', 'business': '通信事業'},
                                  {'scope_type': 'business', 'business': ''},
                                  {'scope_type': 'unknown'}, 'all'])
def test_scope_is_fail_closed(value):
    with pytest.raises(HTTPException) as exc:
        normalize_scope(value)
    assert exc.value.status_code == 422


def test_access_rechecks_active_and_rejects_staff(db):
    staff = dict(db.execute("SELECT * FROM users WHERE id='u_staff_a'").fetchone())
    with pytest.raises(HTTPException):
        get_access(db, staff)
    viewer = dict(db.execute("SELECT * FROM users WHERE id='u_viewer'").fetchone())
    assert get_access(db, viewer) == {'read_only': True, 'scope_type': 'business', 'business': '通信事業'}
    db.execute("UPDATE users SET active=0 WHERE id='u_viewer'")
    with pytest.raises(HTTPException):
        get_access(db, viewer)
    owner = dict(db.execute("SELECT * FROM users WHERE id='u_owner'").fetchone())
    assert get_access(db, owner)['read_only'] is False


def test_initializer_does_not_overwrite_existing_identity_or_grant(db):
    db.execute("UPDATE management_access SET business='教育事業' WHERE user_id='u_viewer'")
    init_management(db, seed_demo=True)
    assert db.execute("SELECT business FROM management_access WHERE user_id='u_viewer'").fetchone()[0] == '教育事業'
    assert db.execute("SELECT count(*) FROM users WHERE login='viewer01'").fetchone()[0] == 1


def test_retired_person_existing_cases_do_not_disappear(db):
    case(db)
    db.execute("UPDATE users SET active=0 WHERE id='u_staff_a'")
    data = summary(db)
    assert data['summary']['total'] == 2
    assert data['population']['cases_without_active_master'] == 1
    assert data['summary']['exceptions'] == 1
    assert data['issues'][0]['key'] == 'missing_master'


def test_current_csv_mismatch_is_detected_before_manual_acceptance(db):
    cid = confirmed(db)
    db.execute("UPDATE external_checks SET matches=0,external_net_yen=30001,discrepancy_json='{}' WHERE case_id=?", (cid,))
    data = summary(db)
    assert data['summary']['mismatched'] == 1
    assert data['summary']['matched'] == 0
    assert data['summary']['owner_approved'] == 0
    assert data['summary']['exceptions'] == 1


def test_stale_revision_cannot_appear_approved_or_reconciled(db):
    cid = confirmed(db)
    db.execute('UPDATE cases SET revision=3 WHERE id=?', (cid,))
    data = summary(db)
    assert data['summary']['owner_approved'] == 0
    assert data['summary']['matched'] == 0
    assert data['summary']['unreconciled'] == 2
    assert data['summary']['exceptions'] == 1


def test_paid_record_and_person_receipt_are_separate(db):
    cid = confirmed(db)
    payment(db, cid)
    db.execute("UPDATE cases SET status='receipt_pending' WHERE id=?", (cid,))
    before = summary(db)['summary']
    assert before['company_transfer_recorded'] == 1
    assert before['company_transfer_complete'] == 1
    assert before['receipt_confirmed'] == before['complete'] == 0
    receipt(db, cid)
    after = summary(db)['summary']
    assert after['receipt_confirmed'] == after['complete'] == 1


def test_fully_paid_receipt_pending_is_not_overdue(db):
    cid = confirmed(db)
    db.execute('INSERT INTO payment_due_dates VALUES(?,?,?,?,?)',
               (cid, '2026-12-10', 'CONTRACT', 'u_admin', STAMP))
    assert summary(db)['summary']['overdue'] == 1
    payment(db, cid)
    db.execute("UPDATE cases SET status='receipt_pending' WHERE id=?", (cid,))
    assert summary(db)['summary']['overdue'] == 0
    assert summary(db)['summary']['incomplete'] == 2


def test_open_dispute_blocks_green_completion_even_if_legacy_status_complete(db):
    cid = confirmed(db)
    payment(db, cid)
    receipt(db, cid)
    db.execute('INSERT INTO disputes VALUES(?,?,?,?,?,?,?)',
               ('dispute', cid, 'u_staff_a', 'UNRESOLVED', 'open', STAMP, None))
    data = summary(db)
    assert data['summary']['complete'] == data['summary']['receipt_confirmed'] == 0
    assert data['summary']['exceptions'] == 1
    assert next(s for s in data['stages'] if s['key'] == 'integrity_review')['count'] == 1


def test_refund_after_receipt_requires_new_confirmation(db):
    cid = confirmed(db)
    payment(db, cid)
    receipt(db, cid)
    payment(db, cid, event='refund', amount=1000, pid='pay_z')
    data = summary(db)
    assert data['summary']['company_transfer_complete'] == 0
    assert data['summary']['receipt_confirmed'] == data['summary']['complete'] == 0
    assert 'stale_receipt' in {x['key'] for x in data['issues']}
    assert 'payment_amount_mismatch' in {x['key'] for x in data['issues']}


def test_failed_payment_after_complete_is_visible(db):
    cid = confirmed(db)
    payment(db, cid)
    receipt(db, cid)
    payment(db, cid, event='failed', pid='pay_z')
    data = summary(db)
    assert data['summary']['complete'] == 0
    assert data['summary']['exceptions'] == 1
    assert 'payment_failed' in {x['key'] for x in data['issues']}


def test_japan_date_boundary_and_preserved_caller_transaction(db):
    data = get_summary(db, PERIOD, on=datetime(2026, 12, 9, 16, tzinfo=timezone.utc))
    assert data['as_of_date'] == '2026-12-10'
    assert not db.in_transaction
    db.execute('BEGIN IMMEDIATE')
    get_summary(db, PERIOD)
    assert db.in_transaction
    db.rollback()
