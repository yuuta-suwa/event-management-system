# Ver.3.4 API一覧

自動抽出元：FastAPI登録ルート（2026-12-09）。実際の入出力は同梱openapi JSONとPydanticモデルを参照。

業務API：56 メソッド・パス。`/health`、`/`、静的資産、Swaggerは別。

| Method | Path | Function |
|---|---|---|
| GET | `/api/admin/audit` | `audit_list` |
| POST | `/api/admin/cases/{cid}/accounting-accept` | `accounting_accept` |
| POST | `/api/admin/cases/{cid}/calculate` | `admin_calculate` |
| POST | `/api/admin/cases/{cid}/contract-due` | `set_contract_due` |
| POST | `/api/admin/cases/{cid}/payments` | `record_payment` |
| POST | `/api/admin/cases/{cid}/return` | `return_case` |
| POST | `/api/admin/cases/{cid}/schedule` | `schedule_payment` |
| GET | `/api/admin/dashboard` | `dashboard` |
| GET | `/api/admin/due-alerts` | `due_alerts` |
| POST | `/api/admin/due-alerts/run` | `run_due_alerts` |
| POST | `/api/admin/expenses/{eid}/approve` | `approve_expense` |
| GET | `/api/admin/exports-log` | `exports_log` |
| GET | `/api/admin/ledger.csv` | `ledger_export` |
| GET | `/api/admin/outbox` | `outbox_list` |
| POST | `/api/admin/performances/{pid}/verify` | `verify_performance` |
| GET | `/api/admin/policies` | `policy_statuses` |
| GET | `/api/admin/rates` | `list_rates` |
| POST | `/api/admin/rates` | `update_rates` |
| GET | `/api/admin/rates/proposals` | `rate_proposals` |
| POST | `/api/admin/rates/proposals` | `propose_rate` |
| POST | `/api/admin/reconciliation/import-csv` | `import_external` |
| GET | `/api/admin/reconciliation/template.csv` | `external_template` |
| GET | `/api/admin/reconciliation/{cid}` | `list_independent` |
| POST | `/api/admin/reminders/run` | `run_reminders` |
| GET | `/api/admin/sheets-view/{view_name}.csv` | `sheets_view` |
| GET | `/api/admin/statement-snapshots/{cid}` | `list_snapshots` |
| GET | `/api/archive` | `archive` |
| GET | `/api/cases` | `list_cases` |
| POST | `/api/cases` | `open_case` |
| GET | `/api/cases/{cid}` | `detail` |
| POST | `/api/cases/{cid}/expenses` | `expense_add` |
| POST | `/api/cases/{cid}/growthup-demo-import` | `growthup_import` |
| POST | `/api/cases/{cid}/performances` | `performance_add` |
| POST | `/api/cases/{cid}/receipt` | `confirm_receipt` |
| POST | `/api/cases/{cid}/staff-approve` | `staff_approve` |
| GET | `/api/cases/{cid}/statement.pdf` | `statement_pdf` |
| POST | `/api/cases/{cid}/submit` | `submit` |
| POST | `/api/cases/{cid}/workdays` | `workday_add` |
| DELETE | `/api/cases/{cid}/workdays/{work_date}` | `workday_delete` |
| POST | `/api/evidence` | `evidence_upload` |
| GET | `/api/evidence/{eid}` | `evidence_get` |
| POST | `/api/integrations/line/webhook` | `line_webhook` |
| POST | `/api/login` | `login` |
| POST | `/api/logout` | `logout` |
| POST | `/api/management/line/link-code` | `line_link_code` |
| GET | `/api/management/line/status` | `own_line_status` |
| GET | `/api/management/summary` | `management_summary` |
| GET | `/api/meta` | `meta` |
| GET | `/api/notifications` | `get_notifications` |
| POST | `/api/owner/cases/{cid}/approve` | `owner_approve` |
| GET | `/api/owner/line/queue` | `line_queue` |
| POST | `/api/owner/line/queue` | `line_queue_preview` |
| GET | `/api/owner/line/recipients` | `line_recipients` |
| PATCH | `/api/owner/line/recipients/{user_id}` | `line_recipient_update` |
| POST | `/api/owner/rates/proposals/{pid}/approve` | `owner_apply_rate` |
| GET | `/api/session` | `session` |

## 認可

Cookieセッションと書込時CSRF。管理閲覧者はsession/logoutと許可されたmanagement APIだけ。LINE WebhookだけはCookieではなくLINE生本文署名で検証。HTTPのキュー作成は非ライブ限定で、送信は独立workerのみ。
