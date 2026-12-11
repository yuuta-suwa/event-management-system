#!/usr/bin/env python3
"""LINE summary worker. Default mode is dry_run. Does not start a scheduler.

Run from the source root with PYTHONPATH=.; install a 5-minute cron to call
--scheduled only after reviewing all release gates and LINE_SETUP.md.
"""
from __future__ import annotations

import argparse
import json
from calendar import monthrange
from datetime import datetime, timedelta, timezone

from server.db import connect
from server.line_integration import LineConfig, LineError, JST, init_line, enqueue_summary, dispatch, utc_time
from server.management import get_summary


def summary_factory(db, period, scope_type, business):
    return get_summary(db, period, {'scope_type': scope_type, 'business': business})


def scheduled_periods(db, now_dt=None):
    """Current operational month + unfinished prior months + prior closing window."""
    local = utc_time(now_dt).astimezone(JST)
    today = local.date()
    current = today.strftime('%Y-%m')
    # Include stored 'complete' rows for aggregate integrity verification too:
    # an unresolved dispute or later reversal can invalidate that old label.
    periods = {row['period'] for row in db.execute('SELECT DISTINCT period FROM cases WHERE period<?', (current,))}
    if today.day >= monthrange(today.year, today.month)[1] - 3 or db.execute('SELECT 1 FROM cases WHERE period=? LIMIT 1', (current,)).fetchone():
        periods.add(current)
    if today.day <= 3:
        periods.add((today.replace(day=1) - timedelta(days=1)).strftime('%Y-%m'))
    return sorted(periods)


def run_scheduled(db, config, now_dt=None, transport=None):
    now = utc_time(now_dt)
    local = now.astimezone(JST)
    queued = skipped = 0
    for period in scheduled_periods(db, now):
        aggregate = summary_factory(db, period, 'all', None)
        counts = aggregate['summary']
        if counts.get('total', 0) == 0:
            continue
        if counts.get('incomplete', 0) == 0:
            monitored = db.execute("SELECT 1 FROM line_outbox WHERE period=? AND event_key NOT LIKE 'complete:%' LIMIT 1", (period,)).fetchone()
            recent = db.execute('SELECT 1 FROM cases WHERE period=? AND updated_at>=? LIMIT 1',
                                (period, (now - timedelta(days=1)).isoformat(timespec='seconds'))).fetchone()
            if monitored or recent:
                result = enqueue_summary(db, period, summary_factory, kind='daily', event_key='complete:' + period, now_dt=now, config=config)
                queued += result['queued']
                skipped += result['skipped']
            continue
        if local.hour >= 9:
            result = enqueue_summary(db, period, summary_factory, kind='daily', now_dt=now, config=config)
            queued += result['queued']
            skipped += result['skipped']
        if counts.get('exceptions', 0) or counts.get('mismatched', 0) or counts.get('overdue', 0):
            result = enqueue_summary(db, period, summary_factory, kind='exception',
                                     event_key='scheduled:' + local.strftime('%Y-%m-%d') + ':' + period,
                                     now_dt=now, config=config)
            queued += result['queued']
            skipped += result['skipped']
    sent = dispatch(db, config=config, transport=transport, now_dt=now, limit=50)
    return {'queued': queued, 'skipped': skipped, **sent}


def main():
    parser = argparse.ArgumentParser(description='Management LINE outbox worker (offline by default)')
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--scheduled', action='store_true', help='JST daily + scoped exception digests; invoke every 5 minutes')
    modes.add_argument('--once', action='store_true', help='One period enqueue and dispatch')
    modes.add_argument('--dispatch-only', action='store_true', help='Dispatch existing pending messages only')
    parser.add_argument('--period')
    parser.add_argument('--kind', choices=['daily', 'exception'], default='daily')
    parser.add_argument('--event-key', help='Stable key for manual exception requests')
    args = parser.parse_args()
    if args.once and not args.period:
        parser.error('--once requires --period YYYY-MM')
    try:
        config = LineConfig.from_env()
        # init_line is idempotent, and never creates any real recipients or users.
        with connect() as db:
            init_line(db)
            if args.scheduled:
                result = run_scheduled(db, config)
            elif args.once:
                result = enqueue_summary(db, args.period, summary_factory, kind=args.kind,
                                         event_key=args.event_key, config=config)
                result.update(dispatch(db, config=config))
            else:
                result = dispatch(db, config=config)
        print(json.dumps(result, ensure_ascii=False))
    except LineError as exc:
        print(json.dumps({'error': str(exc), 'status': exc.status}, ensure_ascii=False))
        raise SystemExit(2)


if __name__ == '__main__':
    main()
