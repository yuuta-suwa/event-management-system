# AIBL response evaluation / LEI STYLE payment system Ver3.3

Reviewed: 2026-12-08 | Source: uploaded AIBL response workbook | Boundaries: synthetic demo only

## Source integrity

- Total questions: 42; answered: 10 (2 feasible, 8 conditional); unanswered: 32.
- Question identifiers and respondent language are copied below verbatim from the uploaded workbook.
- All implementation decisions and alternative proposals are the assistant engineering assessment, NOT AIBL approvals.
- The work was not run inside Claude Code and has not been deployed into real company systems.

## Decision register

| Source | Decision | Demo coverage | Go-live constraint |
|---|---|---|---|
| Q01 | Conditional feasibility for 20-100 | Local staff/admin/owner end-to-end | 20 x 2 business x 3 month PoC, production acceptance |
| Q02 | Use PostgreSQL-class transactional DB, strong access controls | SQLite-only local demo | Migrate to Postgres + audited policies + private storage |
| Q03 | Keep four read-only reporting views, not 23 mirrored sheets | Four admin-only CSV exports | Implement true Sheets service sync with retry + reconciliation |
| Q05 | Version pay rates by person, business and effective date | Versioned rates and two-person approval | Signed company contract rule, impact simulation and business-default priority |
| Q06 | Accountant must set tax, withholdings and rounding | Unapproved policies block owner; seeded demo-only policy | Written accountant decisions and an approved tax implementation |
| Q08 | Independent reconciliation needs another originating dataset | Numbers-like CSV import and seven-column diff | Accountant-owned export process, common ID, source authenticity |
| Q15 | Both approve exact same statement revision/hash | Enforced in prototype | Real concurrency, atomic transactions, identity/MFA controls |
| Q19 | Contract payment due independent of approval | Due date and alerts independent of approvals | Signed contract rule and unresolved-approval payment exception policy |
| Q27 | JST month-end 7 day alert window with dedupe | JST schedule logic, role-based notifications and outbox | Real scheduler, email delivery, PWA push on physical devices |
| Q36 | Zero operational cost not guaranteed | Demo local can run without service charges | 12 month storage/backups/mail/cost and production availability plan |

## AIBL answered questions - selected source excerpts

These are quotations from the uploaded Excel, not assistant inventions.

### Q01: 全体成立性 / 条件付き

Full trace: `docs/AIBL_DECISION_REGISTER_Ver3.3.md`.
Migration: `docs/PRODUCTION_MIGRATION_PLAN_Ver3.3.md`.
Features: `docs/FEATURE_MATRIX_AIBL_Ver3.3.md`.
Test results: `docs/TEST_REPORT_AIBL_Ver3.3.md`.
