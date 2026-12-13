"""Ver.3.5 Frosted Glass UI (W1) regression tests. Synthetic data only, no network.

Covers the server/data side of the UI phase:
- frozen accounting / tax / approval files stay byte-identical to the Ver3.4 release,
- the approved design's fictional numbers (20/18/16/12, mismatch 1, unreconciled 3)
  are reproduced by real API aggregation and are mutually consistent (UI-10),
- the dashboard scope filter can only narrow, never widen, DB-derived access (UI-08/12),
- the drill-down classification is sent to full administrators only,
- static front-end contracts (no hard-coded KPI values, tokens, fallbacks, PWA cache).
Browser checks live in tests/browser_smoke_v35.py.
"""
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import server.db as store
from test_mvp import env, login, admin_role  # noqa: F401  (pytest fixture import)

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / 'web'
sys.path.insert(0, str(ROOT / 'scripts'))

# Calculation, tax, approval-hash, CSV and DB-schema files stay byte-identical to Ver.3.4.
# server/main.py left this list with the Ver.3.5 email spec change (owner decision): only the
# startup hook, /health flags and the viewer allowlist changed. LINE files were removed.
FROZEN = ['server/domain.py', 'server/external_csv.py', 'server/aibl33_routes.py', 'server/db.py']


@pytest.mark.parametrize('path', FROZEN)
def test_accounting_tax_and_approval_files_are_unchanged_from_ver34(path):
    manifest = json.loads((ROOT / 'RELEASE_MANIFEST_SHA256.json').read_text())
    files = manifest.get('files', manifest)
    assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == files[path]['sha256']


def summary(c, query=''):
    r = c.get('/api/management/summary' + query)
    assert r.status_code == 200, r.text
    return r.json()


def test_design_scenario_numbers_are_reproduced_and_consistent(env):
    from seed_ui_design_scenario import seed
    seed('2026-11')
    admin_role(env, 'owner01')
    data = summary(env, '?period=2026-11')
    q = data['summary']
    assert data['population']['expected_cases'] == 20
    expected = {'submitted': 18, 'unsubmitted': 2, 'matched': 16, 'mismatched': 1, 'unreconciled': 3,
                'staff_approved': 15, 'owner_approved': 14, 'company_transfer_recorded': 13,
                'receipt_confirmed': 12, 'complete': 12, 'incomplete': 8, 'exceptions': 1}
    assert {k: q[k] for k in expected} == expected
    # 16 + 1 + 3 = 20: matched / mismatch / unreconciled are mutually exclusive and exhaustive.
    assert q['matched'] + q['mismatched'] + q['unreconciled'] == data['population']['expected_cases']
    # 18 - 16 = 2 must NOT be shown as "unreconciled": unreconciled also contains unsubmitted.
    assert q['submitted'] - q['matched'] != q['unreconciled']
    actions = data['actions']
    assert len(actions) == data['actions_total'] == q['incomplete']
    by_class = {k: sum(a['reconciliation'] == k for a in actions) for k in ('mismatch', 'unreconciled')}
    assert by_class == {'mismatch': 1, 'unreconciled': 3}
    unsubmitted = [a for a in actions if a['reconciliation'] == 'unreconciled'
                   and a['status'] in ('not_started', 'draft', 'returned')]
    assert len(unsubmitted) == 2
    # The read-only viewer sees the same aggregate but no individual rows.
    admin_role(env, 'viewer01')
    view = summary(env, '?period=2026-11')
    assert view['summary'] == q and view['actions'] == []
    assert 'サンプルスタッフ' not in json.dumps(view, ensure_ascii=False)


@pytest.fixture
def two_businesses(env):
    with store.connect() as db:
        db.execute('INSERT INTO rate_rules VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   ('rate_u_staff_b_event', 'u_staff_b', 'イベント事業', 12000, 2000, 2, 13000, '15', 1,
                    '2026-01-01', None))
    return env


def test_full_admin_scope_filter_narrows(two_businesses):
    c = two_businesses
    admin_role(c, 'owner01')
    all_data = summary(c, '?period=2026-12')
    assert all_data['scope_filterable'] is True
    assert all_data['business_options'] == ['イベント事業', '通信事業']
    assert all_data['population']['expected_cases'] == 3
    event = summary(c, '?period=2026-12&business=' + 'イベント事業')
    assert event['scope']['label'] == 'イベント事業'
    assert event['population']['expected_cases'] == 1
    assert {a['business'] for a in event['actions']} == {'イベント事業'}
    assert c.get('/api/management/summary?period=2026-12&business=存在しない事業').status_code == 422
    # Blank value means "no narrowing", identical to omitting it.
    assert summary(c, '?period=2026-12&business=')['population'] == all_data['population']


def test_viewer_cannot_widen_scope_through_filter(two_businesses):
    c = two_businesses
    admin_role(c, 'viewer01')
    own = summary(c, '?period=2026-12&business=通信事業')
    assert own['scope_filterable'] is False
    assert own['business_options'] == ['通信事業']
    assert own['actions'] == []
    assert 'イベント事業' not in json.dumps(own, ensure_ascii=False)
    assert c.get('/api/management/summary?period=2026-12&business=イベント事業').status_code == 403
    assert c.get('/api/management/summary?period=2026-12&scope_type=all&business=').json()['scope']['business'] == '通信事業'


def test_staff_cannot_read_dashboard_even_with_filter(two_businesses):
    login(two_businesses)
    assert two_businesses.get('/api/management/summary?business=通信事業').status_code == 403


def test_notice_summary_carries_no_drilldown_rows(env):
    from server.management_routes import summary_for_notice
    with store.connect() as db:
        data = summary_for_notice(db, '2026-12', 'all', None)
    assert data['actions'] == [] and 'business_options' not in data
    assert 'サンプルスタッフ' not in json.dumps(data, ensure_ascii=False)


# ---------- static front-end contracts ----------
JS = (WEB / 'main.js').read_text()
CSS = (WEB / 'styles.css').read_text()
HTML = (WEB / 'index.html').read_text()


def test_kpis_are_bound_to_api_fields_not_design_constants():
    for literal in ('18 / 20', '18/20', '16/20', '12/20', '>18<', '>16<', '>12<', '>20<'):
        assert literal not in JS
    for field in ('q.submitted', 'q.matched', 'q.complete', 'q.mismatched', 'q.unreconciled',
                  'q.staff_approved', 'q.owner_approved', 'q.company_transfer_recorded', 'q.receipt_confirmed'):
        assert field in JS


def test_dashboard_information_order_matches_approved_design():
    body = JS[JS.index('function adminHome()'):]
    body = body[:body.index('\nfunction ')]
    order = [body.index(x) for x in ('kpiSummary(', 'priorityAlert(', 'nextActions(', 'monthlyPipeline(', 'mailSettingsLink(')]
    assert order == sorted(order)


def test_design_tokens_and_fallbacks_exist():
    for token in ('--ink:#0c1537', '--primary:#5041e9', '--frost-surface:rgba(255,255,255,.78)', '--glass-blur:22px',
                  '--text-secondary:#445477', '--warning-ink:#8e4700', '--success-ink:#146b50', '--page-bg:#e9eefd'):
        assert token in CSS
    for query in ('@supports not ((-webkit-backdrop-filter:blur(1px)) or (backdrop-filter:blur(1px)))',
                  '@media (prefers-reduced-transparency:reduce)', '@media (prefers-contrast:more)',
                  '@media (prefers-reduced-motion:reduce)', 'html.reduce-transparency'):
        assert query in CSS
    for width in ('max-width:1279px', 'max-width:1023px', 'max-width:767px', 'max-width:374px'):
        assert width in CSS
    assert '<body class="v35">' in HTML and 'Ver.3.5' in HTML
    # No raster image is used as the UI itself.
    assert not re.search(r'url\([^)]*\.(png|jpe?g|webp)', CSS)
    assert not re.search(r'url\([^)]*approved', CSS) and '<img' not in JS + HTML


def test_viewer_branch_never_renders_case_links():
    body = JS[JS.index('function nextActions('):JS.index('function drillList(')]
    assert 'canDrill?' in body
    home = JS[JS.index('function adminHome()'):]
    assert "canDrill?drillList(d):''" in home
    assert "const canDrill=!state.user.observer_only&&Array.isArray(d.actions)" in home


def test_service_worker_never_caches_api_or_documents():
    sw = (WEB / 'sw.js').read_text()
    assets = re.search(r"STATIC_ASSETS=\[(.*?)\]", sw).group(1)
    assert '/api' not in assets and '.pdf' not in assets
    assert "STATIC_CACHE='lei-payment-demo-v3-5-0'" in sw


@pytest.mark.skipif(shutil.which('node') is None, reason='node is not installed')
@pytest.mark.parametrize('name', ['main.js', 'sw.js'])
def test_javascript_syntax(name):
    subprocess.run(['node', '--check', str(WEB / name)], check=True)


def test_mentor_review_is_display_only_and_management_only():
    """Mentor decision sheet (demo): no server writes, no personal data, not offered to applicants."""
    body = JS[JS.index('const MENTOR_GROUPS='):JS.index('const STAFF_FLOW=')]
    assert 'api(' not in body and 'mutate(' not in body and 'fetch(' not in body
    assert 'full_name' not in body and 'state.cases' not in body and 'state.detail' not in body
    assert '選択内容は保存されず、計算にも反映されません' in body
    handlers = JS[JS.index("if(action==='mentor-summary')"):JS.index("if(action==='mobile-menu')")]
    assert 'api(' not in handlers and 'mutate(' not in handlers
    assert "if(state.tab==='mentor'&&state.user.role==='admin')return mentorPage();" in JS
    staff_nav = JS[JS.index("if(state.user.role==='staff')return [["):]
    assert "'mentor'" not in staff_nav[:staff_nav.index('\n')]


def test_line_ui_is_fully_removed_and_email_ui_is_dry_run_only():
    # 2026-12-13 spec change: LINE notifications replaced by email (owner decision).
    outside_mentor = JS[:JS.index('const MENTOR_ITEMS=')] + JS[JS.index('function mentorPage('):]
    assert 'LINE' not in outside_mentor and '/line/' not in JS and 'linePage' not in JS
    assert '.line-preview' not in CSS and '.line-link' not in CSS
    for path in ('/api/me/email', '/api/me/email/verify', '/api/me/email/active', '/api/owner/email/recipients/', '/api/owner/email/queue'):
        assert path in JS
    body = JS[JS.index('function ownEmailPanel('):JS.index('function mailPage(')]
    # Owner panel shows staff only as counts; addresses are masked server-side.
    assert 'state.emailStaff' in body and 'address_masked' in body and 'full_name' not in body
    assert 'メールは実際には送信しません' in JS and 'メールは送信していません' in JS
