#!/usr/bin/env python3
"""Email notification worker (Ver.3.5). Dry-run only: it never sends mail.

It creates outbox records for active, verified recipients and marks them
`dry_run` after re-checking the recipient. There is no SMTP/provider client in
this phase; EMAIL_MODE=live is refused. Run from the source root with
PYTHONPATH=. and DEMO_MODE=1.
"""
from __future__ import annotations

import argparse
import json
import re

from server.db import connect
from server.email_notifications import EmailConfig, EmailError, dispatch_dry_run, enqueue, init_email
from server.management import get_summary


def summary_factory(db, period, scope_type, business):
    return get_summary(db, period, {'scope_type': scope_type, 'business': business})


def main():
    parser = argparse.ArgumentParser(description='Email outbox worker (dry_run only)')
    parser.add_argument('--period', required=True)
    parser.add_argument('--kind', choices=['daily', 'exception', 'staff'], default='daily')
    parser.add_argument('--event-key', help='Stable key for an exception digest')
    args = parser.parse_args()
    if not re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])', args.period):
        parser.error('period must be YYYY-MM')
    config = EmailConfig.from_env()
    if config.mode == 'live':
        raise SystemExit('EMAIL_MODE=live is not implemented in this phase.')
    with connect() as db:
        init_email(db)
        try:
            queued = enqueue(db, args.period, summary_factory, kind=args.kind, event_key=args.event_key, config=config)
            recorded = dispatch_dry_run(db, config=config)
        except EmailError as error:
            raise SystemExit(str(error))
    print(json.dumps({**queued, **recorded}, ensure_ascii=False))


if __name__ == '__main__':
    main()
