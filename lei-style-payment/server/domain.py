"""Reward calculation and reminder rules, detached from database for testing."""
from __future__ import annotations
from datetime import date, timedelta
from calendar import monthrange
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json


def yen(value) -> int:
    return int(Decimal(str(value)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def expense_amount(kind: str, km, rate_yen_km, amount_yen, toll_yen=0, parking_yen=0) -> int:
    if kind == 'car':
        if Decimal(str(km)) < 0 or Decimal(str(rate_yen_km)) < 0:
            raise ValueError('距離・単価は負数にできません')
        return yen(Decimal(str(km))*Decimal(str(rate_yen_km))) + int(toll_yen or 0) + int(parking_yen or 0)
    if kind in ('transit', 'pass'):
        if int(amount_yen or 0) < 0:
            raise ValueError('交通費は負数にできません')
        return int(amount_yen or 0)
    raise ValueError('未対応の交通方式です')


def select_day_rate(verified_results: int, base_rate: int, tier_threshold: int, tier_day_rate: int):
    return tier_day_rate if tier_threshold is not None and verified_results >= tier_threshold else base_rate


def calc_statement(workdays: list, performances: list, expenses: list, rate: dict, rate_history: list | None = None) -> dict:
    # This is a demo model, NOT a finalized legal/tax policy.
    unique_days = {row['work_date'] for row in workdays}
    verified = sum(int(p['count']) for p in performances if p['verified'])
    pending = sum(int(p['count']) for p in performances if not p['verified'])
    selected_rate = select_day_rate(verified, int(rate['day_rate']), rate.get('tier_threshold'), int(rate.get('tier_day_rate') or rate['day_rate']))
    rate_history = rate_history or [rate]
    day_breakdown=[]
    for work_date in sorted(unique_days):
        matching=[r for r in rate_history if r.get('effective_from','0000-01-01')<=work_date and (not r.get('effective_to') or work_date<=r['effective_to'])]
        if not matching:raise ValueError(f'{work_date} の報酬マスタがありません')
        applied=max(matching,key=lambda r:(r.get('effective_from',''),int(r['version'])))
        day_rate=select_day_rate(verified,int(applied['day_rate']),applied.get('tier_threshold'),int(applied.get('tier_day_rate') or applied['day_rate']))
        day_breakdown.append({'date':work_date,'day_rate_yen':day_rate,'master_version':int(applied['version'])})
    base=sum(r['day_rate_yen'] for r in day_breakdown)
    bonus = verified * int(rate.get('performance_unit_yen') or 0)
    approved_expenses = sum(int(e['calculated_yen']) for e in expenses if e['approved'])
    pending_expenses = sum(int(e['calculated_yen']) for e in expenses if not e['approved'])
    net = base + bonus + approved_expenses
    detail = dict(workdays=len(unique_days), verified_results=verified, pending_results=pending,
        rate_yen=selected_rate, day_rate_breakdown=day_breakdown, base_yen=base, performance_yen=bonus,
        approved_expenses_yen=approved_expenses, pending_expenses_yen=pending_expenses,
        demo_adjustment_yen=0, planned_net_yen=net, rate_version=int(rate['version']),
        is_tax_rule_finalized=False)
    digest = hashlib.sha256(json.dumps(detail, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    detail['calc_hash'] = digest
    return detail


def reminder_days(year: int, month: int) -> list[date]:
    last = date(year,month,monthrange(year, month)[1]); return [last + timedelta(days=d) for d in range(-3,4)]


def reminder_stage(case: dict | None, paid: bool = False) -> str | None:
    if not case or case['status'] in ('draft','returned'):
        return 'claim_missing' if not case or case['status']=='draft' else 'claim_returned'
    if case['status'] in ('submitted','reviewing','needs_reconciliation'):
        return 'admin_review'
    if case['status']=='staff_pending': return 'staff_approval'
    if case['status']=='owner_pending': return 'owner_approval'
    # Never chase receipt until a payment event actually exists.
    if case['status']=='receipt_pending' and paid: return 'receipt_confirmation'
    return None
