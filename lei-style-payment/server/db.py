"""Small, isolated SQLite demo store. Production migration to durable DB required."""
import os, sqlite3, hashlib, secrets, json
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv('PAYMENT_DB_PATH', str(BASE/'storage'/'demo.sqlite3')))

def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds')

def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(DB_PATH), timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA journal_mode=WAL')
    db.execute('PRAGMA busy_timeout=15000')
    return db

SCHEMA = '''
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, login TEXT NOT NULL UNIQUE, full_name TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('staff','admin')), owner_flag INTEGER NOT NULL DEFAULT 0, password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), csrf TEXT NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rate_rules(id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), business TEXT NOT NULL, day_rate INTEGER NOT NULL, performance_unit_yen INTEGER NOT NULL DEFAULT 0, tier_threshold INTEGER, tier_day_rate INTEGER, car_rate_yen_km TEXT NOT NULL DEFAULT '15', version INTEGER NOT NULL, effective_from TEXT NOT NULL, effective_to TEXT, UNIQUE(user_id,business,version));
CREATE TABLE IF NOT EXISTS cases(id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), business TEXT NOT NULL, period TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft', revision INTEGER NOT NULL DEFAULT 1, statement_json TEXT, calc_hash TEXT, planned_net_yen INTEGER, reconciliation_status TEXT NOT NULL DEFAULT 'unverified', reconciliation_source TEXT, accounting_accepted_at TEXT, staff_approved_revision INTEGER, owner_approved_revision INTEGER, confirmed_at TEXT, scheduled_date TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(user_id,business,period));
CREATE TABLE IF NOT EXISTS workdays(id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), work_date TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'manual', UNIQUE(case_id,work_date));
CREATE TABLE IF NOT EXISTS performances(id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), kind TEXT NOT NULL, result_ref TEXT NOT NULL, count INTEGER NOT NULL, verified INTEGER NOT NULL DEFAULT 0, UNIQUE(case_id,result_ref));
CREATE TABLE IF NOT EXISTS expenses(id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), travel_date TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('car','transit','pass')), origin TEXT NOT NULL, destination TEXT NOT NULL, purpose TEXT NOT NULL, km TEXT, rate_yen_km TEXT, amount_yen INTEGER NOT NULL DEFAULT 0, toll_yen INTEGER NOT NULL DEFAULT 0, parking_yen INTEGER NOT NULL DEFAULT 0, calculated_yen INTEGER NOT NULL, approved INTEGER NOT NULL DEFAULT 0, evidence_id TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidences(id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id), object_path TEXT NOT NULL, original_name TEXT NOT NULL, mime TEXT NOT NULL, sha256 TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS payment_events(id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), event_type TEXT NOT NULL CHECK(event_type IN ('transfer','additional','refund','reversal','failed')), amount_yen INTEGER NOT NULL, paid_on TEXT NOT NULL, reference TEXT NOT NULL, recorder TEXT NOT NULL REFERENCES users(id), created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), confirmed_by TEXT NOT NULL REFERENCES users(id), received_yen INTEGER NOT NULL, received_on TEXT NOT NULL, payment_revision TEXT NOT NULL, matches INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notifications(id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), case_id TEXT, kind TEXT NOT NULL, title TEXT NOT NULL, detail TEXT NOT NULL, channel TEXT NOT NULL, local_date TEXT NOT NULL, created_at TEXT NOT NULL, read_at TEXT, UNIQUE(user_id,case_id,kind,local_date,channel));
CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY, event_type TEXT NOT NULL, payload_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audits(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, case_id TEXT, action TEXT NOT NULL, detail_json TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS disputes(id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), user_id TEXT NOT NULL REFERENCES users(id), message TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS external_checks(
 id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), revision INTEGER NOT NULL,
 calc_hash TEXT NOT NULL, source_id TEXT NOT NULL, source_type TEXT NOT NULL,
 external_workdays INTEGER NOT NULL, external_results INTEGER NOT NULL,
 external_expenses_yen INTEGER NOT NULL, external_net_yen INTEGER NOT NULL,
 discrepancy_json TEXT NOT NULL, matches INTEGER NOT NULL CHECK(matches IN (0,1)),
 imported_by TEXT NOT NULL REFERENCES users(id), imported_at TEXT NOT NULL,
 UNIQUE(case_id,revision,source_id));
CREATE INDEX IF NOT EXISTS idx_checks_case ON external_checks(case_id,revision,imported_at);
CREATE TABLE IF NOT EXISTS statement_snapshots(
 id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), revision INTEGER NOT NULL,
 calc_hash TEXT NOT NULL, statement_json TEXT NOT NULL, recorded_by TEXT NOT NULL,
 recorded_at TEXT NOT NULL, UNIQUE(case_id,revision,calc_hash));
CREATE TABLE IF NOT EXISTS rate_proposals(
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), business TEXT NOT NULL,
 day_rate INTEGER NOT NULL, performance_unit_yen INTEGER NOT NULL, tier_threshold INTEGER,
 tier_day_rate INTEGER, car_rate_yen_km TEXT NOT NULL, effective_from TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected')),
 proposer_id TEXT NOT NULL REFERENCES users(id), approved_by TEXT REFERENCES users(id),
 created_at TEXT NOT NULL, reviewed_at TEXT);
CREATE TABLE IF NOT EXISTS policy_decisions(
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), business TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('undecided','demo_approved','approved')),
 source_reference TEXT NOT NULL, decided_by TEXT NOT NULL, decided_at TEXT,
 UNIQUE(user_id,business));
CREATE TABLE IF NOT EXISTS payment_due_dates(
 case_id TEXT PRIMARY KEY REFERENCES cases(id), due_on TEXT NOT NULL,
 policy_reference TEXT NOT NULL, set_by TEXT NOT NULL REFERENCES users(id),
 set_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS due_date_history(
 id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), before_date TEXT,
 after_date TEXT NOT NULL, reason TEXT NOT NULL, changed_by TEXT NOT NULL REFERENCES users(id), changed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS export_events(
 id TEXT PRIMARY KEY, export_kind TEXT NOT NULL, export_filter TEXT,
 actor_id TEXT NOT NULL REFERENCES users(id), created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_cases_period ON cases(period,status);
CREATE INDEX IF NOT EXISTS idx_notifications_owner ON notifications(user_id,created_at);
'''

def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    key=hashlib.pbkdf2_hmac('sha256',password.encode(),salt,210000)
    return f'{salt.hex()}:{key.hex()}'

def verify_password(password: str, stored: str) -> bool:
    try:
        salt,key=stored.split(':')
        actual=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),210000)
        return secrets.compare_digest(actual.hex(), key)
    except (ValueError,TypeError): return False

def audit(db,who,case_id,action,detail=None):
    db.execute('INSERT INTO audits VALUES(?,?,?,?,?,?)',(secrets.token_hex(12),who,case_id,action,json.dumps(detail or {},ensure_ascii=False),now()))

def outbox(db,kind,payload):
    db.execute('INSERT INTO outbox VALUES(?,?,?,?,?)',(secrets.token_hex(12),kind,json.dumps(payload,ensure_ascii=False),'queued',now()))

def init_db():
    with connect() as db:
        db.executescript(SCHEMA)
        if os.getenv('DEMO_MODE','0')!='1': return
        for uid,login,name,role,owner in [
          ('u_staff_a','staff01','サンプルスタッフA','staff',0),
          ('u_staff_b','staff02','サンプルスタッフB','staff',0),
          ('u_admin','admin01','サンプル管理者','admin',0),
          ('u_owner','owner01','サンプル社長','admin',1)]:
            if not db.execute('SELECT 1 FROM users WHERE id=?',(uid,)).fetchone():
                db.execute('INSERT INTO users VALUES(?,?,?,?,?,?,1)',(uid,login,name,role,owner,hash_password('Demo-Only!2026')))
        for uid in ['u_staff_a','u_staff_b']:
            if not db.execute('SELECT 1 FROM policy_decisions WHERE user_id=? AND business=?',(uid,'通信事業')).fetchone():
                db.execute('INSERT INTO policy_decisions VALUES(?,?,?,?,?,?,?)',(
                    'demo_policy_'+uid,uid,'通信事業','demo_approved',
                    'SYNTHETIC ONLY / NO REAL TAX RULES','u_owner',now()))
        for uid,base,bonus,tier,high in [('u_staff_a',15000,3500,3,17000),('u_staff_b',12500,2500,2,14500)]:
            if not db.execute('SELECT 1 FROM rate_rules WHERE user_id=?',(uid,)).fetchone():
                db.execute('INSERT INTO rate_rules VALUES(?,?,?,?,?,?,?,?,?,?,?)',('rate_'+uid,uid,'通信事業',base,bonus,tier,high,'15',1,'2026-01-01',None))
