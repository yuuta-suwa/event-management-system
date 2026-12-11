# LEI STYLE 報酬申請＆管理システム Ver.3.3 — Claude Code 引継ぎ

## AIBL answer-driven Ver3.3 changes (2026-12-08)

This version supersedes the prior manual comparison: **do not treat a typed accounting amount as independent verification**.
The operator must import accountant-originated Numbers/finance CSV (7 fixed columns); a row is matched by stable staff_id + period + business, each component must match, and approval requires the same case revision and calculation hash.
- New: `/api/admin/reconciliation/template.csv`, `/api/admin/reconciliation/import-csv`, `/api/admin/reconciliation/{case_id}`.
- New: `/api/admin/rates/proposals`, `/api/owner/rates/proposals/{id}/approve` with different-person approval and historic rule versions.
- New: `/api/admin/cases/{case_id}/contract-due`, `/api/admin/due-alerts`, `/api/admin/due-alerts/run`.
- New: `/api/admin/sheets-view/{monthly|transfers|exceptions|masters}.csv`, `exports-log`, `statement-snapshots`.
- Change: monthly reminders use task-role routing and owner/admin digests, 7-day JST cadence; paid receipt request only after registered payment.
- Change: calculation is stopped if a performance unit price changes midmonth but performance recognition dates are absent.
- All changes use synthetic data only; 40 automated tests and mocked-PC/mobile browser render smoke tests.

**NOT implemented:** live PostgreSQL/Supabase or RLS, actual Google Sheets automatic synchronization, verified Numbers export source/signer, real Growth UP API, sending push/email, commercial hosting, real tax rules, MFA, regulator-grade immutable retention, authentic bank attestation, restore/load testing.

Consult `docs/AIBL_DECISION_REGISTER_Ver3.3.md`, `docs/PRODUCTION_MIGRATION_PLAN_Ver3.3.md` and the separate full 42-question AIBL evaluation workbook for specific release gates.

## 現在地
- **動作する検証版を実装済み**: FastAPI + SQLite（ローカル）+ Vanilla JS/CSS PWA + PDF生成。架空データのみ。
- `scripts/run_demo.sh` でローカル起動、`scripts/run_tests.sh` でテスト。
- **本番公開は禁止**。`DEMO_MODE=1` 指定でのみ起動し、本番用の認証とデータ保護は未完成。
- 現在の開発はClaude Code環境ではなく、ローカル検証環境で行った。Claude Codeへソースを取り込んで継続すること。

## 不変条件
1. 当月の本人申請→業務別・個人別の報酬計算→会社の外部根拠との照合→経理受理→本人承認→社長承認→確定→振込記録→本人入金確認→完了。
2. **銀行振込はアプリで実行しない**。会社の経理が外部で振込み、管理者が記録する。
3. 同じ明細の `revision` と `calc_hash` に本人と社長が承認する。計算が変更された場合は双方再承認。
4. 利用者区分は一般利用者・管理者。管理者のうち社長に最終承認権限がある。
5. 稼働日（手動またはGrowth UP日報）、成果実績、交通費（定期/都度/車km×単価、証憑）を記録する。
6. 成果報酬は会社の確認済み成果のみ対象。実績連動単価は日当計算ルールで対応。
7. 月末3日前〜翌月3日までの7日間は未処理工程の担当者へ1日1回通知。振込前に入金確認催促を出さない。
8. PDF・CSV・ZIPの12ヶ月／年度別出力。原本・金銭・承認の履歴を失わない。
9. 正式保存期間は税務・個人情報規程の判断待ち。長期保管の法令適合は未検証。
10. 税区分・源泉・消費税・調整額は会社決裁前。**デモの金額を正式支払額に使わない**。

## 技術 / 開発
- API: `server/main.py`, DB: `server/db.py`, ビジネスルール: `server/domain.py`
- UI: `web/main.js`, `web/styles.css`, `web/index.html`, `web/sw.js`
- テスト: `tests/test_mvp.py`, 画面モック描画: `tests/visual_smoke.py`
- 外部APIのキーや本番の社員情報を直接コードに埋め込まない。
- ローカルテストは `DEMO_MODE=1 PYTHONPATH=. pytest -q`。
- 修正のたびにテスト+TypeScript化/静的検査（本番移行時）を行う。

## 実際の外部接続状況（2026-12-08）
- Growth UP: **未接続**。架空4日分の模擬日報取込のみ。
- Google Sheets: **未接続**。管理者のCSV出力あり。
- Numbers: **未接続**。Numbers/経理CSVを取り込んで項目別に比較するデモ方式。CSVの出所の真正性は未検証。
- Eメール: **未接続**。通知outboxに未送信イベントを記録。
- Web Push: Service Workerは登録可能だが、VAPID・配信サーバー・実機テスト **未実施**。
- 銀行: 一切未接続・振込機能なし。

## 次の開発順序
1. 社長・経理へ税処理・支払期日・成果確定条件・実費精算規程を確認。
2. 本番用認証/MFA/アカウント招待、個人データ隔離とバックアップ・復元、外部公開防御を実装。
3. Growth UP実API仕様を確認し、日付・担当者IDの同定・二重登録を検証。
4. DBの正本をPostgreSQL系へ移し、スプレッドシートは管理用の同期台帳にする。
5. Google Sheets、プライベート証憑保管、メール、VAPID Pushを段階接続。
6. PDF改訂・訂正/追加振込/返金など長期利用時の例外処理を完全実装。
7. 100名規模の同時負荷・iPhone/Android実機での通知・税務書類の復元試験。
8. 本番使用は社長・経理・管理者が受入試験を承認するまで禁止。
