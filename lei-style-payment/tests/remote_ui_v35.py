"""Ver.3.5 remote UI check: 5 roles x PC / iPad / iPhone on a deployed demo URL.

Chromium with device emulation (viewport, DPR, touch, user agent). This is not a
real Safari/WebKit or a physical device. Fictional data only; no writes.

  LEI_BASE_URL=https://lei-style-payment-demo.vercel.app \
  VERCEL_AUTOMATION_BYPASS_SECRET=... \
  python tests/remote_ui_v35.py --output docs/qa/remote_v35
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

PASSWORD = 'Demo-Only!2026'
ROLES = ['owner01', 'admin01', 'viewer01', 'staff01', 'staff02']
DEVICES = {'pc': None, 'ipad': 'iPad Pro 11', 'iphone': 'iPhone 15'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', type=Path, required=True)
    a = ap.parse_args()
    base = os.environ.get('LEI_BASE_URL', 'https://lei-style-payment-demo.vercel.app').rstrip('/')
    bypass = os.environ.get('VERCEL_AUTOMATION_BYPASS_SECRET', '')
    a.output.mkdir(parents=True, exist_ok=True)
    results = []
    launch = {'headless': True, 'args': ['--no-sandbox']}
    if os.environ.get('CHROMIUM_EXECUTABLE_PATH'):
        launch['executable_path'] = os.environ['CHROMIUM_EXECUTABLE_PATH']
    if os.environ.get('HTTPS_PROXY'):
        launch['proxy'] = {'server': os.environ['HTTPS_PROXY']}
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch)
        for dev, name in DEVICES.items():
            profile = dict(p.devices[name]) if name else {'viewport': {'width': 1440, 'height': 900}, 'device_scale_factor': 1}
            profile.pop('default_browser_type', None)
            for role in ROLES:
                ctx = browser.new_context(**profile, extra_http_headers={'x-vercel-protection-bypass': bypass} if bypass else {})
                page = ctx.new_page()
                errors, http_fail = [], []
                page.on('pageerror', lambda e: errors.append(str(e)[:200]))
                ignored = ('The script resource is behind a redirect',)  # sw.js fetch lacks the QA bypass header
                page.on('console', lambda m: m.type == 'error' and not m.text.startswith(ignored)
                        and not (m.text.startswith('Failed to load resource') and '401' in m.text)  # API 401s are checked via http_errors
                        and errors.append(m.text[:200]))
                page.on('response', lambda r: r.status >= 400 and '/api/session' not in r.url and http_fail.append(f'{r.status} {r.url.replace(base, "")}'))
                page.goto(base + '/', wait_until='networkidle')
                page.fill('input[name=login]', role)
                page.fill('input[name=password]', PASSWORD)
                t_login = time.time()
                page.click('#loginForm button[type=submit]')
                try:
                    page.wait_for_function("() => /ログアウト|終了/.test(document.querySelector('#app').innerText)", timeout=30000)
                except Exception:
                    pass
                login_seconds = round(time.time() - t_login, 2)
                page.wait_for_load_state('networkidle')
                page.wait_for_timeout(800)
                text = page.inner_text('#app')
                toast = page.inner_text('#toast') if page.locator('#toast.visible').count() else ''
                overflow = page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth')
                small = page.evaluate("""() => [...document.querySelectorAll('button, a, select, input')].filter(e => {
                    const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
                    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && (r.height < 44 || r.width < 44);
                }).length""")
                logged_in = 'ログアウト' in text or '終了' in text
                if role in ('owner01', 'admin01', 'viewer01'):
                    content_ok = '申請済' in text and '照合一致' in text and '全工程完了' in text
                else:
                    content_ok = '今月の申請' in text and '報酬確認' in text
                shot = a.output / f'ui_{dev}_{role}.png'
                page.screenshot(path=str(shot), full_page=True)
                item = {'device': dev, 'role': role, 'logged_in': logged_in, 'content_ok': content_ok,
                        'horizontal_overflow_px': overflow, 'tap_targets_under_44px': small,
                        'login_seconds': login_seconds, 'js_errors': errors, 'http_errors': http_fail, 'toast': toast, 'screenshot': shot.name}
                item['ok'] = logged_in and content_ok and overflow <= 0 and not errors and not http_fail
                results.append(item)
                print(('PASS ' if item['ok'] else 'FAIL ') + f'{dev:6} {role:8} login={logged_in} content={content_ok} '
                      f'login={login_seconds}s overflow={overflow} small={small} errors={len(errors)} http={http_fail[:3]} toast={toast[:60]}', flush=True)
                ctx.close()
        browser.close()
    passed = sum(r['ok'] for r in results)
    (a.output / 'ui_remote_prod_20261212.json').write_text(json.dumps({'base': base, 'passed': passed, 'total': len(results), 'results': results}, ensure_ascii=False, indent=2))
    print(f'\n{passed}/{len(results)} passed')
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
