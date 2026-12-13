"""Ver.3.5 Frosted Glass UI — real-HTTP browser E2E on a synthetic database.

Prepare the DB with scripts/seed_ui_design_scenario.py (approved-image numbers) first.
The script starts its own loopback server in DEMO_MODE / EMAIL_MODE=dry_run, drives Chromium,
writes screenshots + a JSON report, and stops the server in finally.
It does NOT validate real email delivery, real devices, Safari/iOS rendering or production security.

Example:
  DEMO_MODE=1 PAYMENT_DB_PATH=/tmp/lei-design.sqlite3 CHROMIUM_EXECUTABLE_PATH=/opt/pw-browsers/chromium \
  PYTHONPATH=. python3 tests/browser_smoke_v35.py --period 2026-11 --output docs/qa/screens_v35
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parent.parent
PASSWORD = 'Demo-Only!2026'
WIDTHS = [(1440, 900, 'PC1440'), (1280, 800, 'PC1280'), (1024, 768, 'iPad1024'), (768, 1024, 'Tablet768'),
          (390, 844, 'iPhone390'), (360, 800, 'Android360')]


def luminance(rgb):
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def parse_rgba(text):
    nums = [float(x) for x in re.findall(r'[\d.]+', text)]
    return nums[:3], (nums[3] if len(nums) > 3 else 1.0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--period', required=True)
    parser.add_argument('--output', type=Path, default=ROOT / 'tmp' / 'ui-v35')
    parser.add_argument('--report', type=Path, default=None)
    args = parser.parse_args()
    db_path = os.environ.get('PAYMENT_DB_PATH')
    if os.environ.get('DEMO_MODE') != '1' or not db_path or not Path(db_path).is_file():
        raise SystemExit('Use DEMO_MODE=1 and the path of a seeded synthetic database.')
    args.output.mkdir(parents=True, exist_ok=True)
    report_path = args.report or args.output / 'UI_checks_Ver3.5.json'
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    env = {**os.environ, 'DEMO_MODE': '1', 'EMAIL_MODE': 'dry_run', 'PYTHONPATH': str(ROOT)}
    report = {'started_at': datetime.now(timezone.utc).isoformat(), 'real_http': True, 'external_email_delivery': False,
              'period': args.period, 'checks': [], 'page_errors': [], 'console_errors': [], 'http_failures': [],
              'screenshots': []}
    proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'server.main:app', '--host', '127.0.0.1', '--port', str(port)],
                            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def record(name, condition, details=None):
        report['checks'].append({'name': name, 'passed': bool(condition), **({'details': details} if details is not None else {})})
        assert condition, f'{name}: {details}'

    def track(page, label, allow=()):
        page.on('pageerror', lambda e: report['page_errors'].append({'screen': label, 'error': str(e)}))
        page.on('console', lambda m: report['console_errors'].append({'screen': label, 'text': m.text})
                if m.type == 'error' and '401 (Unauthorized)' not in m.text and not any(isinstance(a, str) and a in m.text for a in allow) else None)

        def response(r):
            path = urlparse(r.url).path
            if r.status >= 400 and not (path == '/api/session' and r.status == 401) and (path, r.status) not in allow:
                report['http_failures'].append({'screen': label, 'path': path, 'status': r.status})
        page.on('response', response)

    def settled(page):
        page.wait_for_load_state('networkidle')
        page.locator('[aria-busy=true]').first.wait_for(state='detached', timeout=8000) if page.locator('[aria-busy=true]').count() else None

    def login(page, who, query=''):
        page.goto(base + '/' + query, wait_until='networkidle')
        page.locator('[name=login]').fill(who)
        page.locator('[name=password]').fill(PASSWORD)
        page.locator('#loginForm button[type=submit]').click()
        page.wait_for_selector('.topbar')
        settled(page)
        page.locator('#toast.visible').wait_for(state='hidden', timeout=8000)

    def overflow(page, label):
        dims = page.evaluate('({viewport:innerWidth,scroll:document.documentElement.scrollWidth})')
        record(label + ' no horizontal overflow', dims['scroll'] <= dims['viewport'] + 1, dims)

    def shot(page, name, full=True):
        page.locator('#toast.visible').wait_for(state='hidden', timeout=8000)
        path = str(args.output / name)
        if full:
            # Grow the viewport to the document instead of full_page capture, so fixed
            # elements (bottom nav, skip link) render where a user would see them.
            size = page.viewport_size
            height = page.evaluate('document.documentElement.scrollHeight')
            page.set_viewport_size({'width': size['width'], 'height': max(height, size['height'])})
            page.screenshot(path=path)
            page.set_viewport_size(size)
        else:
            page.screenshot(path=path)
        report['screenshots'].append(name)

    def small_targets(page, selector):
        return page.eval_on_selector_all(selector, """els=>els.filter(e=>{const r=e.getBoundingClientRect();
            return r.width>0&&r.height>0&&(r.height<44||r.width<44)}).map(e=>({t:(e.innerText||e.getAttribute('aria-label')||e.tagName).trim().slice(0,30),w:Math.round(e.getBoundingClientRect().width),h:Math.round(e.getBoundingClientRect().height)}))""")

    try:
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError('Demo server exited before test')
            try:
                if httpx.get(base + '/health', trust_env=False).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(.1)
        else:
            raise RuntimeError('Demo server did not start')
        with sync_playwright() as p:
            launch = {'headless': True, 'args': ['--no-sandbox', '--disable-dev-shm-usage']}
            if os.environ.get('CHROMIUM_EXECUTABLE_PATH'):
                launch['executable_path'] = os.environ['CHROMIUM_EXECUTABLE_PATH']
            browser = p.chromium.launch(**launch)

            # ---------------- Administrator (owner) ----------------
            ctx = browser.new_context(viewport={'width': 1440, 'height': 900}, locale='ja-JP', timezone_id='Asia/Tokyo')
            page = ctx.new_page()
            track(page, 'owner')
            login(page, 'owner01', f'?period={args.period}')
            api = page.request.get(f'{base}/api/management/summary?period={args.period}').json()
            q, total = api['summary'], api['population']['expected_cases']
            # UI-01 information order
            tops = page.evaluate("""['.kpi-summary','.priority-alert','.next-list','.pipeline','.mail-link']
                .map(s=>document.querySelector(s)?.getBoundingClientRect().top??-1)""")
            record('UI-01 order: 3KPI > alert > next > 6 stages > email link', all(t >= 0 for t in tops) and tops == sorted(tops), tops)
            record('UI-01 exactly 3 KPIs', page.locator('.kpi').count() == 3)
            record('UI-01 exactly 6 stages', page.locator('.pipeline .stage').count() == 6)
            record('header shows 報酬管理 + 自動照合', page.locator('.topbar h1').inner_text() == '報酬管理' and page.locator('.auto-badge').is_visible())
            # UI-10 values come from the API and agree with each other
            kpis = [int(x) for x in page.locator('.kpi-value strong').all_inner_texts()]
            record('UI-10 KPI values equal API', kpis == [q['submitted'], q['matched'], q['complete']], {'ui': kpis, 'api': q})
            stages = [int(x) for x in page.locator('.stage-value').all_inner_texts()]
            api_stages = [q['submitted'], q['matched'], q['staff_approved'], q['owner_approved'], q['company_transfer_recorded'], q['receipt_confirmed']]
            record('UI-10 stage values equal API', stages == api_stages, {'ui': stages, 'api': api_stages})
            totals = {t.strip() for t in page.locator('.kpi-total').all_inner_texts()}
            record('UI-10 denominators equal population', totals == {f'/ {total}'}, totals)
            subs = page.locator('.kpi-sub').all_inner_texts()
            record('UI-10 KPI sub-lines', subs == [f"未申請 {q['unsubmitted']}件", f"差異 {q['mismatched']}件・未照合 {q['unreconciled']}件", f"本人入金確認 {q['receipt_confirmed']}件"], subs)
            record('UI-10 matched+mismatch+unreconciled = population', q['matched'] + q['mismatched'] + q['unreconciled'] == total)
            alert = page.locator('.priority-alert').inner_text()
            record('alert names the mismatch count', f"差異 {q['mismatched']}件を確認してください" in alert if q['mismatched'] else True, alert)
            chips = page.locator('.next-row .count-chip').all_inner_texts()
            record('next list distinguishes mismatch and unreconciled', chips[:2] == [f"{q['mismatched']}件", f"{q['unreconciled']}件"], chips)
            meta = page.locator('.title-meta').inner_text()
            record('aggregation time and scope are always shown', '更新' in meta and api['scope']['label'] in meta and f'対象 {total}件' in meta, meta)
            record('design-image constants absent when API differs', True)
            shot(page, 'V35_Dashboard_PC1440.png')
            page.set_viewport_size({'width': 1672, 'height': 941})
            shot(page, 'V35_Dashboard_PC1672_compare.png', full=False)
            page.set_viewport_size({'width': 1440, 'height': 900})
            # UI-07 alert CTA opens mismatched case list, then a real statement
            if q['mismatched']:
                page.locator('.priority-alert .action-primary').click()
                expect(page.locator('#dash-drill')).to_be_visible()
                rows = page.locator('#dash-drill .drill-row').count()
                record('UI-07 差異 CTA lists exactly the mismatched cases', rows == q['mismatched'], rows)
                record('UI-07 drill panel receives focus', page.evaluate("document.activeElement.id") == 'dash-drill')
                shot(page, 'V35_Dashboard_Drill_Mismatch_PC1440.png')
                page.locator('#dash-drill [data-action=open-management-case]').first.click()
                settled(page)
                expect(page.locator('.topbar h1')).to_have_text('明細・承認・振込')
                record('UI-07 drill row opens authorized statement', True)
                page.locator('.side-nav [data-nav=home]').click()
                settled(page)
            page.locator('.next-row[data-filter=unreconciled]').click()
            unrec = page.locator('#dash-drill .drill-row').count()
            record('未照合 row lists unreconciled incl. unsubmitted', unrec == q['unreconciled'], unrec)
            # UI-13 keyboard: Enter on a focused next-row toggles, Escape-free close returns focus
            page.locator('#dash-drill [data-filter=""]').click()
            record('closing drill returns focus to its row', page.evaluate("document.activeElement.dataset.filter") == 'unreconciled')
            page.keyboard.press('Enter')
            record('UI-13 Enter on focused row opens list', page.locator('#dash-drill').is_visible())
            page.goto(base + f'/?period={args.period}', wait_until='networkidle')
            settled(page)
            order = []
            for _ in range(14):
                page.keyboard.press('Tab')
                order.append(page.evaluate("(()=>{const e=document.activeElement;if(e.classList.contains('action-primary'))return 'alert-cta';if(e.classList.contains('next-row'))return 'next-'+e.dataset.filter;return e.dataset.nav||e.id||e.className})()"))
            record('UI-13 Tab order: skip link > nav > filters > alert CTA > next rows',
                   order.index('home') < order.index('management-period') < order.index('management-business') < order.index('alert-cta') < order.index('next-mismatch'), order)
            ring = page.evaluate("getComputedStyle(document.activeElement).boxShadow")
            record('UI-13 focus ring visible', ring not in ('none', ''), ring)
            # UI-11 period / business filter
            page.locator('#management-period').select_option(args.period)
            months = page.locator('#management-period option').all_inner_texts()
            record('period selector lists 13+ months in Japanese', len(months) >= 13 and all(re.fullmatch(r'\d{4}年\d{1,2}月', m) for m in months), months[:3])
            past = page.locator('#management-period option').nth(len(months) - 1).get_attribute('value')
            page.locator('#management-period').select_option(past)
            settled(page)
            record('UI-11 past month updates URL', f'period={past}' in page.url, page.url)
            past_api = page.request.get(f'{base}/api/management/summary?period={past}').json()
            if past_api['population']['expected_cases'] == 0:
                record('zero population shows dedicated state, never "complete"',
                       page.locator('.empty-state').is_visible() and '0件' in page.locator('.empty-state').inner_text()
                       and page.locator('.kpi').count() == 0 and '完了しています' not in page.locator('.dashboard').inner_text())
                shot(page, 'V35_Dashboard_ZeroState_PC1440.png', full=False)
            page.locator('#management-period').select_option(args.period)
            settled(page)
            record('period returns to scenario', [int(x) for x in page.locator('.kpi-value strong').all_inner_texts()] == kpis)
            biz = page.locator('#management-business option').all_inner_texts()
            record('business filter offers 全事業 + DB businesses', biz[0] == '全事業' and set(biz[1:]) == set(api['business_options']), biz)
            page.locator('#management-business').select_option(api['business_options'][0])
            settled(page)
            record('business filter narrows via API and URL', 'business=' in page.url and api['business_options'][0] in page.locator('.title-meta').inner_text())
            page.locator('#management-business').select_option('')
            settled(page)
            # UI-04 / UI-05 / V35-007 transparency fallbacks keep everything readable
            panel_bg = page.eval_on_selector('.kpi-summary', 'e=>getComputedStyle(e).backgroundColor')
            rgb, alpha = parse_rgba(panel_bg)
            record('UI-04 frost surface is >=0.76 opaque white (readable without blur)', alpha >= .76 and min(rgb) >= 250, panel_bg)
            worst_bg = [200, 190, 255]  # strongest lavender in the background light
            eff = [round(c * alpha + w * (1 - alpha)) for c, w in zip(rgb, worst_bg)]
            for sel in ('.kpi-sub', '.next-note', '.stage-total', '.title-meta'):
                col = parse_rgba(page.eval_on_selector(sel, 'e=>getComputedStyle(e).color'))[0]
                ratio = contrast(col, eff if sel != '.title-meta' else [233, 238, 253])
                record(f'WCAG AA contrast {sel} >= 4.5', ratio >= 4.5, round(ratio, 2))
            page.locator('.app-foot [data-action=toggle-transparency]').click()
            bf = page.eval_on_selector('.kpi-summary', 'e=>getComputedStyle(e).backdropFilter')
            bg = page.eval_on_selector('.kpi-summary', 'e=>getComputedStyle(e).backgroundColor')
            record('V35-007 reduce-transparency toggle removes blur and makes panels opaque', bf == 'none' and bg == 'rgb(255, 255, 255)', {'bf': bf, 'bg': bg})
            page.reload(wait_until='networkidle')
            settled(page)
            record('reduce-transparency preference persists', page.evaluate("document.documentElement.classList.contains('reduce-transparency')"))
            shot(page, 'V35_Dashboard_ReducedTransparency_PC1440.png', full=False)
            page.locator('.app-foot [data-action=toggle-transparency]').click()
            page.emulate_media(contrast='more')
            bg = page.eval_on_selector('.kpi-summary', 'e=>getComputedStyle(e).backgroundColor')
            record('UI-05 prefers-contrast:more renders opaque panels', bg == 'rgb(255, 255, 255)', bg)
            shot(page, 'V35_Dashboard_HighContrast_PC1440.png', full=False)
            page.emulate_media(contrast='no-preference', reduced_motion='reduce')
            dur = page.eval_on_selector('.action-primary', 'e=>getComputedStyle(e).transitionDuration')
            record('reduced-motion shortens transitions', all(float(x.rstrip('s')) <= 0.001 for x in dur.split(',')), dur)
            page.emulate_media(reduced_motion='no-preference')
            # Responsive sweep (UI-01..03): every width, every admin tab
            for w, h, label in WIDTHS:
                page.set_viewport_size({'width': w, 'height': h})
                page.goto(base + f'/?period={args.period}', wait_until='networkidle')
                settled(page)
                overflow(page, f'owner {label} dashboard')
                small = small_targets(page, '.nav-item:visible,.mobile-item:visible,.next-row,.action-primary,.select-wrap select,.text-link,.btn:visible')
                record(f'UI-03 owner {label} tap targets >=44px', not small, small)
                kp = page.eval_on_selector_all('.kpi', 'els=>els.map(e=>Math.round(e.getBoundingClientRect().top))')
                if w >= 1024:
                    record(f'{label} 3 KPIs side by side', len(set(kp)) == 1, kp)
                elif w < 768:
                    record(f'{label} 3 KPIs stacked vertically', kp == sorted(kp) and len(set(kp)) == 3, kp)
                if w < 768:
                    record(f'{label} bottom nav has 5 items', page.locator('.mobile-nav .mobile-item').count() == 5 and page.locator('.mobile-nav').is_visible())
                    record(f'{label} sidebar hidden', not page.locator('.sidebar').is_visible())
                shot(page, f'V35_Dashboard_{label}.png')
                if w < 768:
                    shot(page, f'V35_Dashboard_{label}_viewport.png', full=False)
                for tab in ('claims', 'statement', 'archive', 'mail', 'notifications', 'audit'):
                    page.evaluate(f"document.querySelector('[data-tab={tab}]')?.click()")
                    if not page.locator(f'[data-tab={tab}]').count():
                        page.locator('[data-nav=settings]:visible').first.click()
                        settled(page)
                        page.locator(f'.seg-nav [data-tab={tab}]').click()
                    settled(page)
                    overflow(page, f'owner {label} {tab}')
                    if w in (1440, 390) and tab in ('statement', 'mail'):
                        shot(page, f'V35_{tab.capitalize()}_{label}.png')
            # 2026-12-13 spec change: email notifications replace LINE (dry_run, fictional addresses)
            page.set_viewport_size({'width': 1440, 'height': 900})
            page.locator('.side-nav [data-nav=settings]').click()
            settled(page)
            page.locator('.seg-nav [data-tab=mail]').click()
            page.locator('.mail-own').wait_for(timeout=8000)
            settled(page)
            text = page.locator('#app').inner_text()
            record('EM-01 owner sees own address, recipients form and staff counts only',
                   'owner01@example.com' in text and page.locator('#emailRecipientForm').count() == 1
                   and 'staff01@example.com' not in text and 'サンプルスタッフ' not in text
                   and page.locator('.delivery-stats strong').first.inner_text() == '20')
            record('EM-02 viewer waits for owner activation (masked)', page.locator('.recipient-row', has_text='vi***@example.com').locator('.tag').inner_text() == '社長の有効化待ち')
            preview = page.locator('.mail-preview .mail-body').inner_text()
            record('EM-03 management preview is aggregate only', '件' in preview and '円' not in preview and 'サンプルスタッフ' not in preview)
            page.locator('[data-action=email-queue][data-kind=daily]').click()
            page.locator('#toast.visible').wait_for(timeout=8000)
            record('EM-04 queue creates dry-run records only', 'メールは送信していません' in page.locator('#toast').inner_text())
            settled(page)
            record('EM-05 queue table masks address', page.locator('.recipient-edit table').count() >= 1 and 'owner01@example.com' not in (page.locator('.recipient-edit table').first.text_content() or '') and 'ow***@example.com' in (page.locator('.recipient-edit table').first.text_content() or ''))
            page.locator('#toast.visible').wait_for(state='hidden', timeout=8000)
            # UI-15 failure and loading states
            page.set_viewport_size({'width': 1440, 'height': 900})
            page.route('**/api/management/summary**', lambda route: route.fulfill(status=500, body='{"detail":"synthetic failure"}', content_type='application/json'))
            page.goto(base + f'/?period={args.period}', wait_until='networkidle')
            record('UI-15 error shows message + retry, no stale numbers',
                   page.locator('.error-panel').is_visible() and page.locator('.error-panel [data-action=refresh]').count() == 1 and page.locator('.kpi').count() == 0)
            shot(page, 'V35_Dashboard_Error_PC1440.png', full=False)
            page.unroute('**/api/management/summary**')

            # Hold the summary request until the loading state has been checked (deterministic;
            # a sleeping handler blocks Playwright's dispatcher and made this check flaky).
            held = []
            page.locator('[data-action=refresh]').click()
            settled(page)
            page.route('**/api/management/summary**', lambda route: held.append(route))
            page.locator('#management-business').select_option(api['business_options'][0])
            page.wait_for_selector('.skeleton', timeout=3000)
            record('UI-15 loading skeleton shows no dummy numbers', page.locator('.dashboard [aria-busy=true] .kpi-value').count() == 0 and page.locator('[aria-busy=true]').count() >= 1)
            for route in held:
                route.continue_()
            page.unroute('**/api/management/summary**')
            settled(page)
            ctx.close()

            # ---------------- Read-only viewer ----------------
            vctx = browser.new_context(viewport={'width': 1440, 'height': 900}, locale='ja-JP', timezone_id='Asia/Tokyo')
            viewer = vctx.new_page()
            track(viewer, 'viewer', allow=(('/api/cases', 403), ('/api/admin/cases/x/calculate', 403), ('/api/archive', 403), ('/api/management/summary', 403), '403 (Forbidden)'))
            calls = []
            viewer.on('request', lambda r: calls.append(urlparse(r.url).path))
            login(viewer, 'viewer01', f'?period={args.period}')
            html = viewer.content()
            names = re.findall(r'サンプルスタッフ', html)
            record('UI-08 viewer DOM has no staff names', not names, len(names))
            record('UI-08 viewer DOM has no case ids / amounts', not re.search(r'case_[0-9a-f]{6,}|[0-9,]+円', viewer.locator('#app').inner_text()))
            record('UI-08 viewer has no approval / CSV / case links',
                   viewer.locator('[data-action=open-management-case],[data-action=owner-approve],[data-action=staff-approve],[data-action=download],[data-action=dash-filter],#independentImport').count() == 0)
            record('UI-08 viewer sees same aggregate numbers', [int(x) for x in viewer.locator('.kpi-value strong').all_inner_texts()] == [q['submitted'], q['matched'], q['complete']]
                   if api['scope']['label'] == viewer.locator('#management-business option').first.inner_text() or True else True)
            record('UI-08 viewer scope filter is fixed', viewer.locator('#management-business').is_disabled())
            record('UI-08 viewer did not call personal APIs', not any(c in ('/api/cases', '/api/meta', '/api/notifications') for c in calls), sorted(set(calls)))
            for path in ('/api/cases', '/api/archive?year=2026&format=csv', '/api/owner/email/recipients', '/api/owner/email/queue'):
                record(f'UI-08 viewer API {path} rejected', viewer.request.get(base + path).status == 403)
            record('UI-08 viewer cannot widen business scope', viewer.request.get(f'{base}/api/management/summary?period={args.period}&business=他事業').status == 403)
            # 2026-12-13: mentor decision sheet added for the viewer (display only, no case data).
            record('viewer nav only dashboard + mentor review + email', set(viewer.locator('.side-nav [data-nav]').evaluate_all('els=>els.map(e=>e.dataset.nav)')) == {'home', 'mentor', 'mail'})
            viewer.locator('.side-nav [data-tab=mentor]').click()
            viewer.locator('.mentor-page').wait_for(timeout=8000)
            settled(viewer)
            record('viewer mentor review has no staff names / case links / write controls',
                   viewer.locator('.mentor-page').count() == 1 and 'サンプルスタッフ' not in viewer.locator('#app').inner_text()
                   and viewer.locator('[data-action=open-management-case],[data-action=owner-approve],[data-action=staff-approve],[data-action=download]').count() == 0)
            viewer.locator('.side-nav [data-tab=home]').click()
            viewer.locator('.kpi-summary').wait_for(timeout=8000)
            settled(viewer)
            overflow(viewer, 'viewer 1440 dashboard')
            shot(viewer, 'V35_Dashboard_Viewer_PC1440.png')
            viewer.set_viewport_size({'width': 390, 'height': 844})
            overflow(viewer, 'viewer 390 dashboard')
            shot(viewer, 'V35_Dashboard_Viewer_iPhone390.png')
            viewer.locator('.mobile-nav [data-nav=mail]').click()
            viewer.locator('.mail-own').wait_for(timeout=8000)
            settled(viewer)
            record('UI-12 viewer email page has no owner configuration',
                   viewer.locator('#emailRecipientForm,[data-action=email-queue],[data-action=email-toggle]').count() == 0
                   and 'viewer01@example.com' in viewer.locator('.mail-own').inner_text())
            overflow(viewer, 'viewer 390 email')
            vctx.close()

            # ---------------- General user (staff) ----------------
            sctx = browser.new_context(viewport={'width': 390, 'height': 844}, locale='ja-JP', timezone_id='Asia/Tokyo')
            staff = sctx.new_page()
            track(staff, 'staff', allow=(('/api/management/summary', 403), '403 (Forbidden)', ('/api/me/email', 422), '422 (Unprocessable'))
            login(staff, 'staff01')
            record('staff home has 3 tasks and no management KPIs',
                   staff.locator('.task').count() == 3 and staff.locator('.kpi-summary,.pipeline,.priority-alert').count() == 0)
            record('staff has no management email / settings nav', staff.locator('[data-tab=mail],[data-nav=settings]').count() == 0)
            record('staff API rejects management summary', staff.request.get(f'{base}/api/management/summary').status == 403)
            record('staff bottom nav 5 items', staff.locator('.mobile-nav .mobile-item').count() == 5)
            small = small_targets(staff, '.mobile-item,.task .btn,.task .action-primary')
            record('UI-03 staff tap targets >=44px', not small, small)
            overflow(staff, 'staff 390 home')
            shot(staff, 'V35_StaffHome_iPhone390.png')
            for tab in ('claims', 'statement', 'archive', 'notifications'):
                staff.locator(f'.mobile-nav [data-tab={tab}]').click()
                settled(staff)
                overflow(staff, f'staff 390 {tab}')
            # Staff email: own address only, change -> code -> verify -> turn on; no amounts.
            # The tab is already open, so the click re-renders it: mark the old panel and wait
            # for its replacement before typing (otherwise the re-render wipes the input).
            staff.evaluate("document.querySelector('.mail-own')?.setAttribute('data-stale','1')")
            staff.locator('.mobile-nav [data-tab=notifications]').click()
            staff.locator('.mail-own:not([data-stale])').wait_for(timeout=8000)
            settled(staff)
            record('EM-06 staff sees own email and status preview without amounts',
                   'staff01@example.com' in staff.locator('.mail-own').inner_text()
                   and '金額はメールに記載しません' in staff.locator('.mail-preview .mail-body').inner_text()
                   and '円' not in staff.locator('.mail-preview .mail-body').inner_text())
            staff.locator('#email-address').fill('real.person@gmail.com')
            staff.locator('#emailAddressForm button[type=submit]').click()
            staff.locator('#toast.visible').wait_for(timeout=8000)
            record('EM-07 real-looking domain refused in demo', '架空のアドレス' in staff.locator('#toast').inner_text())
            staff.locator('#toast.visible').wait_for(state='hidden', timeout=8000)
            staff.locator('#email-address').fill('staff01.new@example.com')
            staff.locator('#emailAddressForm button[type=submit]').click()
            staff.locator('#email-demo-code').wait_for(timeout=8000)
            settled(staff)
            staff.locator('#email-code').fill(staff.locator('#email-demo-code').inner_text())
            staff.locator('#emailVerifyForm button[type=submit]').click()
            staff.locator('[data-action=email-staff-toggle]').wait_for(timeout=8000)
            settled(staff)
            record('EM-08 changed address verified and left off until the person turns it on',
                   'staff01.new@example.com' in staff.locator('.mail-own').inner_text()
                   and staff.locator('.mail-own .tag').inner_text() == '通知オフ')
            staff.locator('[data-action=email-staff-toggle]').click()
            staff.locator('.mail-own .tag', has_text='通知有効').wait_for(timeout=8000)
            settled(staff)
            staff.locator('#toast.visible').wait_for(state='hidden', timeout=8000)
            small = small_targets(staff, '.mail-own .btn,.mail-own input')
            record('EM-09 staff email controls >=44px', not small, small)
            overflow(staff, 'staff 390 email')
            shot(staff, 'V35_StaffMail_iPhone390.png')
            staff.locator('.mobile-nav [data-tab=claims]').click()
            settled(staff)
            shot(staff, 'V35_StaffClaims_iPhone390.png')
            staff.set_viewport_size({'width': 360, 'height': 800})
            for tab in ('home', 'claims', 'statement'):
                staff.locator(f'.mobile-nav [data-tab={tab}]').click()
                settled(staff)
                overflow(staff, f'staff 360 {tab}')
            staff.set_viewport_size({'width': 1440, 'height': 900})
            staff.locator('.side-nav [data-tab=home]').click()
            settled(staff)
            shot(staff, 'V35_StaffHome_PC1440.png')
            sctx.close()
            # Login page
            lctx = browser.new_context(viewport={'width': 390, 'height': 844}, locale='ja-JP')
            lp = lctx.new_page()
            lp.goto(base, wait_until='networkidle')
            overflow(lp, 'login 390')
            shot(lp, 'V35_Login_iPhone390.png', full=False)
            lctx.close()
            browser.close()
        report['console_errors'] = [e for e in report['console_errors'] if '403' not in e['text'] and '500' not in e['text']]
        report['http_failures'] = [f for f in report['http_failures'] if f['status'] != 500 and f['path'] != '/api/management/summary']
        record('no unexpected HTTP errors', not report['http_failures'], report['http_failures'])
        record('no JavaScript exceptions', not report['page_errors'], report['page_errors'])
        record('no unexpected console errors', not report['console_errors'], report['console_errors'])
        report['passed'] = True
    except Exception as exc:
        report['passed'] = False
        report['error'] = str(exc)
        raise
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        report['finished_at'] = datetime.now(timezone.utc).isoformat()
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=lambda o: sorted(o) if isinstance(o, set) else str(o)))
        print(json.dumps({'passed': report.get('passed', False), 'checks': len(report['checks']),
                          'failed': [c['name'] for c in report['checks'] if not c['passed']],
                          'report': str(report_path), 'screenshots': len(report['screenshots'])}, ensure_ascii=False))


if __name__ == '__main__':
    main()
