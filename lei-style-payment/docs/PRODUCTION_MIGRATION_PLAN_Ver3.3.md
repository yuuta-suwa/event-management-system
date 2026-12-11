# Ver3.3 Technical Architecture / Production Migration Plan (Proposal)

## Role model
Public roles: `staff` / `admin`; `owner_flag` is a restricted administrative permission (NOT a third public role). All staff can only access own cases and PDFs; private files are returned by authorization-checking endpoints only. Production must use MFA or suitably strong enrollment for authorized payout managers.

## Prototype stack (ALREADY BUILT)
`Browser + responsive PWA UI -> FastAPI -> local SQLite -> private local evidence files`. Demo credentials are seeded. Outbound email/push are only enqueued. `DEMO_MODE=1` is mandatory to start; never run this demo on any externally reachable address.

## Proposed live stack (NOT IMPLEMENTED)
`PWA frontend -> authenticated API -> PostgreSQL transactions / RLS -> private object storage + event/outbox -> workers -> email/Web Push + four read-only Google Sheets views`.

- Cloudflare Pages/Workers are options for the frontend and scheduler; a commercial-eligible Vercel plan is another option. Avoid assuming the Vercel Hobby plan permits company production.
- PostgreSQL (e.g. Supabase) is an architecture recommendation from AIBL, **not a live connection or installed integration**.
- Separate source-of-truth tables by actual business grain. Read-only Sheets views: monthly, transfers, exceptions, masters. API writes to the database first and only the sync worker touches Sheets. Journal sync jobs; reconcile row keys nightly. Sheets never writes back to the database.
- Keep payment statement revision/hash immutable and refer to it in independent checks, approvals and payout artifacts. Outbox dispatch should be transactional and idempotent.
- Numbers CSV ingestion requires a controlled accountant-originated export and stable cross-system IDs. Imported contents are not inherently trusted. Each batch needs filename, SHA-256, uploader, time, provenance field, and optional reviewer signature. Currently only a source_id derived from raw file hash and uploader are recorded in the demo.

## Monthly workflow and state machine
1. Staff enters workdays, verified performance leads, transport and evidence; optional Growth UP importer reconciles with manual dates.
2. Admin validates evidence and performance, selects pay rule by business/staff/day and calculates statement revision.
3. Accountant/Numbers exports independent CSV; manager imports batch; mismatched fields route to review; absent external source remains `unverified`.
4. Manager logs receipt only when current revision/hash/CSV match and accountant-reviewed amount matches.
5. Staff signs exact revision; owner separately signs same revision/hash; write immutable approval events.
6. Administrator records contractual due day independent of workflow, schedules and records bank transfer EXTERNALLY executed by accountant.
7. Staff self-reports received amount; compare planned/recorded/received; record discrepancies and resolution as append-only events.
8. Store monthly statement PDF and year CSV/PDF/ZIP, evidence, audit records, repair and retention metadata.

## Data invariants
- One case per user + month + business; separate multi-business settlement aggregate needs a verified design before go-live.
- Workday unique by case + day; evidence private and explicit approval before calculation.
- Rate precedence and overlapping validity in PostgreSQL must use DB constraints; current demo tracks user-business versions and effective windows only.
- Performance requires verification; if performance unit cost changes within month and no event date is supplied, calculation stops (fail-closed).
- Tax withholding/consumption tax/rounding must be approved by accountant; demo has `demo_approved` fixture which must never be deployed.
- Revision/hash-bound independent CSV proof must have no mismatch before accounting acceptance; `staff_approve -> owner_approve` sequence exact.
- Under disputed amounts, do not rewrite paid events; use separate adjustment/refund/correction events and audit.
- Contract due date persists over correction, unsigned approval and recalculation, and late payouts remain visible.
- Date and cron calculations use Asia/Tokyo; notification window is month-end -3 through next month day 3; pay due alerts are separate.

## Security gaps to resolve BEFORE any real data
- PostgreSQL RLS on every exposed table; owner claims in server-held authorization data, never user-editable JWT user metadata. Private storage with signed URL expiry or server-authorized streaming.
- Remove all demo users and demo passwords; formal registration/MFA, session revocation, access audits, audit event retention and intrusion-alert monitoring.
- Strict uploaded file scanning/limit, HEIC handling, legal retention, secure evidence backup separate from DB backup, tested restoration and release rollback.
- Safe CSV export against formula injection, per-user access isolation, cross-staff IDOR attack tests, rate impact review, payments source proof, concurrency and load tests.
- Authorized access to salary/payment data and private evidence is an absolute prerequisite. No external URL for the current demo.

## Adapter backlog / explicit connection states
| Connector | Now | Next gate |
|---|---|---|
| Growth UP daily report | Synthetic import only | Verify consent, source schema, auth and correct day/status |
| Numbers independent CSV | Upload and compare synthetic values | Real accountant-generated export with tamper/provenance controls |
| Google Sheets | Four exportable CSV management views | Live private Sheets API sync worker with idempotence and drift remediation |
| Notification email | Outbox event only | Provider SMTP/API, SPF/DKIM, failure handling and rate limits |
| iOS/Android Push | PWA scaffolding only | VAPID, opted-in devices, service worker and physical device e2e |
| Bank execution | NEVER in app | Only independent accountant-paid record and receipt status |
| PostgreSQL | Not connected | Schema, migration, access policies, backup/restore and race tests |

## Acceptance gates
1. Official contract payout dates + tax/rounding policy approved; sample calculations reconciled to yen.
2. Accountants produce stable-ID CSV; mismatch 1 yen or 1 workday blocks approvals; missing data stays `unverified`.
3. Changed rule revision clears approvals. Different person approves rates, and entire settlement uses same hash.
4. Company independently confirms bank records, reimbursement, additional transfers/refunds while keeping immutable audit.
5. 20 persons x 2 businesses x 3 months synthetic end-to-end run, plus concurrency, identity, backup and phone tests.
6. 12-month costs include invoices, mail, storage, object backup, restore and staff/operator time.
7. Go/No-Go decided by owner, manager and accountant; no live payouts on demo.

## Commands for local smoke and tests
`bash scripts/run_demo.sh`  (localhost only)
`bash scripts/run_tests.sh`  (40 tests)
`node --check web/main.js`  (JS syntax check)
`DEMO_MODE=1 PYTHONPATH=. python tests/visual_smoke.py` (render mock; no end-to-end data)
