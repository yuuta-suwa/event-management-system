"""Real-HTTP browser smoke for the synthetic Ver3.4 local demo.

Requires a database prepared by scripts/seed_ui_demo.py and Playwright Chromium.
No LINE HTTP call is made: the server is forced into dry_run mode.
Example:
 DEMO_MODE=1 PAYMENT_DB_PATH=/tmp/lei-ui.sqlite3 CHROMIUM_EXECUTABLE_PATH=/tmp/chromium \
 PYTHONPATH=. python3 tests/browser_smoke_v34.py --output /tmp/lei-ui-output

This script starts its own loopback server and terminates it in finally.
It does NOT validate real LINE delivery, mobile OS notifications or production security.
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parent.parent

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,default=ROOT/'tmp'/'ui-output')
    parser.add_argument('--report',type=Path,default=ROOT/'tmp'/'UI_checks.json')
    args=parser.parse_args()
    db_path=os.environ.get('PAYMENT_DB_PATH')
    if os.environ.get('DEMO_MODE')!='1' or not db_path or not Path(db_path).is_file():
        raise SystemExit('Use DEMO_MODE=1 and the path of a seeded synthetic database.')
    args.output.mkdir(parents=True,exist_ok=True)
    args.report.parent.mkdir(parents=True,exist_ok=True)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    base=f'http://127.0.0.1:{port}'
    env={**os.environ,'DEMO_MODE':'1','LINE_MODE':'dry_run','PYTHONPATH':str(ROOT)}
    report={'started_at':datetime.now(timezone.utc).isoformat(),'real_http':True,'external_line_delivery':False,'checks':[],'page_errors':[],'console_errors':[],'http_failures':[],'screenshots':[]}
    proc=subprocess.Popen([sys.executable,'-m','uvicorn','server.main:app','--host','127.0.0.1','--port',str(port)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def record(name,condition,details=None):
        report['checks'].append({'name':name,'passed':bool(condition),**({'details':details} if details is not None else {})})
        assert condition,name
    def track(page,label):
        page.on('pageerror',lambda e:report['page_errors'].append({'screen':label,'error':str(e)}))
        page.on('console',lambda m:report['console_errors'].append({'screen':label,'text':m.text}) if m.type=='error' and '401 (Unauthorized)' not in m.text else None)
        def response(r):
            path=urlparse(r.url).path
            if r.status>=400 and not (path=='/api/session' and r.status==401):
                report['http_failures'].append({'screen':label,'path':path,'status':r.status})
        page.on('response',response)
    def settled(page):
        page.wait_for_load_state('networkidle')
        page.locator('#app .error-panel').wait_for(state='hidden')
        page.locator('[aria-busy=true]').wait_for(state='hidden')
    def login(page,who):
        page.goto(base,wait_until='networkidle')
        page.locator('[name=login]').fill(who)
        page.locator('[name=password]').fill('Demo-Only!2026')
        page.locator('#loginForm button[type=submit]').click()
        page.wait_for_selector('.topbar')
        settled(page)
    def tab(page,name):
        loc=page.locator(f'[data-tab="{name}"]:visible')
        if not loc.count():
            page.locator('[data-action=mobile-menu]').click()
            loc=page.locator(f'[data-tab="{name}"]:visible')
        loc.first.click();settled(page)
        title={'claims':'報酬申請・照合','statement':'明細・承認・振込','archive':'履歴・出力','notifications':'アプリ内通知','audit':'マスタ・監査','line':'LINE通知'}.get(name)
        if title:expect(page.locator('.topbar h1')).to_have_text(title)
    def overflow(page,label):
        dims=page.evaluate('({viewport:innerWidth,scroll:document.documentElement.scrollWidth})')
        record(label+' no horizontal overflow',dims['scroll']<=dims['viewport']+1,dims)
    def shot(page,name,full_page=True):
        # Hide only transient toast. Never mask data, network errors or permission state.
        page.locator('#toast.visible').wait_for(state='hidden',timeout=6000)
        page.screenshot(path=str(args.output/name),full_page=full_page)
        report['screenshots'].append(name)
    try:
        for _ in range(100):
            if proc.poll() is not None:raise RuntimeError('Demo server exited before test')
            try:
                if httpx.get(base+'/health',trust_env=False).status_code==200:break
            except httpx.HTTPError:pass
            time.sleep(.1)
        else:raise RuntimeError('Demo server did not start')
        with sync_playwright() as p:
            launch={'headless':True,'args':['--no-sandbox','--disable-dev-shm-usage']}
            if os.environ.get('CHROMIUM_EXECUTABLE_PATH'):launch['executable_path']=os.environ['CHROMIUM_EXECUTABLE_PATH']
            browser=p.chromium.launch(**launch)
            context=browser.new_context(viewport={'width':1440,'height':900},locale='ja-JP',timezone_id='Asia/Tokyo')
            page=context.new_page();track(page,'owner')
            login(page,'owner01')
            record('owner six summary cards',page.locator('.metric-card').count()==6)
            record('owner six milestones',page.locator('.management-stage').count()==6)
            period=page.locator('#management-period').input_value()
            snapshot=page.request.get(base+'/api/management/summary?period='+period).json()
            record('owner summary population matches API',page.locator('.overview-bar').inner_text().startswith(str(snapshot['population']['expected_cases'])))
            record('owner can see next actions',page.locator('.management-action').count()>0)
            record('LINE preview identifies snapshot', '表示イメージ' in page.locator('.line-preview').inner_text() and '送信時点' in page.locator('.line-preview').inner_text())
            overflow(page,'owner 1440 dashboard')
            shot(page,'UI_Dashboard_PC_Ver3_4.png')
            page.set_viewport_size({'width':1600,'height':900})
            shot(page,'PC_Preview_16x9.png',full_page=False)
            page.set_viewport_size({'width':1440,'height':900})
            page.locator('#management-period').fill('2026-11')
            page.locator('#managementPeriodForm button').click();settled(page)
            record('period selector updates URL','period=2026-11' in page.url)
            expect(page.locator('.line-bubble')).to_contain_text('2026-11')
            record('period selector updates summary','2026-11' in page.locator('.line-bubble').inner_text())
            page.locator('#management-period').fill(period)
            page.locator('#managementPeriodForm button').click();settled(page)
            expect(page.locator('.line-bubble')).to_contain_text(period)
            # Each visible action opens a real authorized case, not a dead link.
            page.locator('[data-action=open-management-case]').first.click();settled(page)
            expect(page.locator('.topbar h1')).to_have_text('明細・承認・振込')
            record('dashboard action opens statement','明細・承認・振込' in page.locator('.topbar h1').inner_text())
            for name in ('claims','statement','archive','audit','notifications'):
                tab(page,name);overflow(page,'owner 1440 '+name)
            tab(page,'line')
            record('owner recipient configuration exists',page.locator('#lineRecipientForm').count()==1)
            page.locator('.recipient-edit summary').first.click()
            page.locator('#line-candidate').select_option('u_viewer')
            record('viewer recipient is scoped',page.locator('#line-scope').input_value()=='business')
            record('viewer cannot select all businesses',page.locator('#line-scope option[value=all]').is_disabled())
            page.locator('#lineRecipientForm [name=label]').fill('サンプル監督者')
            page.locator('#lineRecipientForm button[type=submit]').click();settled(page)
            record('unlinked recipient activation disabled',page.locator('[data-action=line-toggle][data-id=u_viewer]').is_disabled())
            page.locator('.recipient-edit summary').first.click()
            page.locator('#line-candidate').select_option('u_owner')
            page.locator('#lineRecipientForm [name=label]').fill('サンプル社長')
            page.locator('#lineRecipientForm button[type=submit]').click();settled(page)
            page.locator('[data-action=line-code]').click()
            page.wait_for_selector('#line-link-text')
            record('link code issued in authenticated UI',page.locator('#line-link-text').inner_text().startswith('連携 '))
            # Reload clears the one-time code from rendered memory before screenshots.
            page.reload(wait_until='networkidle');tab(page,'line')
            record('link code absent in delivered screenshot',page.locator('#line-link-text').count()==0)
            overflow(page,'owner 1440 LINE settings')
            shot(page,'UI_LINE_Settings_Ver3_4.png')
            page.set_viewport_size({'width':390,'height':844})
            tab(page,'home')
            record('mobile bottom navigation visible',page.locator('.mobile-nav').is_visible())
            overflow(page,'owner 390 dashboard')
            shot(page,'UI_Dashboard_Mobile_Full_Ver3_4.png')
            shot(page,'UI_Dashboard_Mobile_Ver3_4.png',full_page=False)
            for name in ('line','claims','statement','archive','audit'):
                tab(page,name);overflow(page,'owner 390 '+name)
            page.set_viewport_size({'width':320,'height':720});tab(page,'home')
            overflow(page,'owner 320 dashboard');tab(page,'line');overflow(page,'owner 320 LINE settings')
            page.locator('.recipient-edit summary').first.click()
            font_size=page.locator('#lineRecipientForm input').first.evaluate('e=>parseFloat(getComputedStyle(e).fontSize)')
            record('mobile form inputs use at least 16px',font_size>=16,{'font_size':font_size})
            context.close()
            # Separate context: no inherited owner cookie or hidden profile data.
            viewer_context=browser.new_context(viewport={'width':390,'height':844},locale='ja-JP',timezone_id='Asia/Tokyo')
            viewer=viewer_context.new_page();track(viewer,'viewer')
            calls=[];viewer.on('request',lambda r:calls.append(urlparse(r.url).path))
            login(viewer,'viewer01')
            record('viewer only has dashboard and LINE navigation',set(viewer.locator('.mobile-nav [data-tab]').evaluate_all('(els)=>els.map(e=>e.dataset.tab)'))=={'home','line'})
            record('viewer does not request personal API',not any(path in ('/api/cases','/api/meta','/api/notifications') for path in calls),calls)
            record('viewer no personal action rows',viewer.locator('.management-action').count()==0)
            record('viewer server rejects cases',viewer.request.get(base+'/api/cases').status==403)
            record('viewer server rejects recipient admin',viewer.request.get(base+'/api/owner/line/recipients').status==403)
            overflow(viewer,'viewer 390 dashboard')
            tab(viewer,'line')
            record('viewer no owner configuration',viewer.locator('#lineRecipientForm').count()==0)
            record('viewer can link own LINE',viewer.locator('[data-action=line-code]').count()==1)
            overflow(viewer,'viewer 390 LINE')
            viewer.set_viewport_size({'width':320,'height':720});overflow(viewer,'viewer 320 LINE')
            viewer_context.close()
            staff_context=browser.new_context(viewport={'width':390,'height':844},locale='ja-JP',timezone_id='Asia/Tokyo')
            staff=staff_context.new_page();track(staff,'staff')
            login(staff,'staff01')
            record('staff no management LINE navigation',staff.locator('[data-tab=line]').count()==0)
            record('staff no aggregate management cards',staff.locator('.metric-grid').count()==0)
            overflow(staff,'staff 390 home')
            for name in ('claims','statement','archive','notifications'):
                tab(staff,name);overflow(staff,'staff 390 '+name)
            tab(staff,'claims')
            record('confirmed case form locked',staff.locator('#addWork input').is_disabled())
            staff.set_viewport_size({'width':320,'height':720});overflow(staff,'staff 320 claims')
            staff_context.close();browser.close()
        record('no unexpected HTTP errors',not report['http_failures'],report['http_failures'])
        record('no JavaScript exceptions',not report['page_errors'],report['page_errors'])
        record('no unexpected browser console errors',not report['console_errors'],report['console_errors'])
        report['passed']=True
    except Exception as exc:
        report['passed']=False;report['error']=str(exc)
        raise
    finally:
        proc.terminate()
        try:proc.wait(timeout=10)
        except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
        report['finished_at']=datetime.now(timezone.utc).isoformat()
        args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(json.dumps({'passed':report.get('passed',False),'checks':len(report['checks']),'report':str(args.report),'screenshots':report['screenshots']},ensure_ascii=False))

if __name__=='__main__':main()
