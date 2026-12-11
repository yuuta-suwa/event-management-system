# Ver3.3 Feature Matrix / explicit scope

| Feature | Demo source implemented | Real integration status | Source |
|---|---|---|---|
| Staff manual workdays and submit | API + UI | Test-only | Existing V3.2 |
| Growth UP data ingestion | Mock 4 days | NOT CONNECTED | Q04/Q07 unanswered |
| Car distance, transit, pass | Formula + evidence check | Company transport policies TBD | Existing V3.2 |
| Verified performance and rates | Verified flag + calculation | Authoritative performance source TBD | Q05/Q07 |
| Mid-month workday pay rule change | Applied per workday | Actual contract case coverage TBD | Q05 |
| Mid-month performance unit change without result dates | BLOCKED (fail closed) | Need result attribution | Q05/Q06 |
| Rate proposal + separate owner approval | Yes | Need company policy and impact review | Q05 |
| Independent reconciliation | Strict CSV upload / 7 fields | Provenance unverified | Q08 |
| Manual typed amount with no independent check | Rejected | Deliberate security rule | Q08 |
| Tax and withholding policy | Demo label, owner blocked if undecided | NOT approved for real users | Q06 |
| Staff/owner same-revision approval | Yes, atomic SQLite demo | PostgreSQL CAS / production auth pending | Q15 |
| Contract due and alerts | Yes, unaffected by revisions | Legal payment exceptions TBD | Q19 |
| Month-end reminders | JST role routing + dedupe | Email/Push not delivered | Q27 |
| Four Sheets management views | Yes (CSV only) | Live Sheets sync NOT CONNECTED | Q03 |
| Archived PDF, CSV and ZIP | Yes (synthetic) | Retention/legal storage TBD | Q25 unanswered |
| Payment recording / staff receipt | Yes (simulated bank records) | No bank API, no actual transfer proof | Q20/21 unanswered |
| Backup, RLS, MFA, real load tests | No | BLOCKED FOR PRODUCTION | Q31-Q36 |

AIBL supplied actual conclusions for only Q01, Q02, Q03, Q05, Q06, Q08, Q15, Q19, Q27, Q36. Remaining 32 questions are not approved.
