# LEI STYLE 報酬申請＆管理システム Ver.3.3 — 実装・検証版

> **注意：実際の報酬や個人情報を登録しないでください。これは架空データで業務手順を検証するプロトタイプであり、本番サービスではありません。**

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

## 何が動くのか

- スタッフ／管理者／社長でログインし、閲覧・操作権限を分離。
- 稼働日を登録。Growth UP日報の**模擬取込**（外部接続なし）を試せる。
- 成果ID・件数を申告→管理者が証拠を検証→実績別単価を適用。
- 交通費は定期券／都度払い／車移動。車は訪問先自由入力＋実走距離km×登録単価、追加で高速・駐車場を計上。
- 添付の写真・PDFは公開静的フォルダには保存せず、本人・管理者のみ取得できる。
- 自動計算・独立Numbers/経理CSV取込と照合・経理受理・本人承認・社長承認の状態管理。
- 振込実績記録（銀行振込はしない）→本人入金報告→差額の記録→完了。
- 年間CSV・PDF・ZIPと、各月の報酬明細PDF出力。
- 月末3日前〜翌月3日の未完了タスク判定とアプリ内通知・外部通知待ちキュー。
- 修正・承認・マスタ変更の操作ログ。

## Mac / Linuxで試す

Python 3.11以上を使用してください。リポジトリフォルダ内で次を実行します。

```bash
bash scripts/run_demo.sh
```

初回は仮想環境を作り、Pythonライブラリをインストールします（インターネット環境が必要です）。起動したらPCのブラウザで `http://127.0.0.1:8765` を開きます。

ログインは **架空アカウントのみ** です。

| ID | 役割 | パスワード |
|---|---|---|
| `staff01` | サンプル申請者A | `Demo-Only!2026` |
| `staff02` | サンプル申請者B | 同上 |
| `admin01` | アプリ管理者 | 同上 |
| `owner01` | 社長（承認権限あり） | 同上 |

**セキュリティ上、起動スクリプトはローカルホストのみにバインドします。共有Wi-Fiやインターネットへポートを公開しないでください。**

## 代表的なテスト操作

1. `staff01` でログインし「報酬申請」から2026年12月・通信事業の案件を作成。
2. 稼働日を入力／模擬Growth UP取込、実績IDと件数、車の移動距離・写真を提出。
3. `admin01` に切り替え、成果実績と交通費を確認し「報酬を自動計算する」を実行。
4. 独立した経理資料の計算額と参照IDを照合画面へ入力し「経理受理」を記録。現在この資料自体は接続されていません。実運用なら人間がNumbers原本などを確認する工程です。
5. `staff01` に戻り、内訳を確認して本人承認。`owner01` で同じ計算版を社長承認。
6. `admin01` が振込予定日・外部振込の実績（架空）を記録し、`staff01` が受取額を報告。金額が一致すれば月次完了、違えば差異対応へ。
7. 「12ヶ月履歴」からPDF、CSV、ZIPを出力。`admin01` は「マスタ・監査」からSheets取込CSV・操作記録も確認。

## テスト

```bash
bash scripts/run_tests.sh
```

2026-12-08時点：自動テスト **40件合格**、UIのPC・モバイル幅の描画確認（ネットワークアクセスを制限されたブラウザでモックAPIを使用）。実端末でのPWA通知受信、外部API連携、同時100名テストは未完了。

## 出力とデータの位置

- デモ用SQLite：`storage/demo.sqlite3`（テストデータのみ）
- 証拠ファイル：`storage/evidences/`（非公開フォルダ、テストデータのみ）
- API：`http://127.0.0.1:8765/docs`（OpenAPI）
- 年間一覧：アプリの「履歴・出力」
- Google Sheets取込CSV：管理者モード→「マスタ・監査」

## 本番化前の主要不足

**Growth UP本番API、Google Sheets自動同期、メール送信、VAPID Push配信、MFA、正規の報酬計算・税区分、法令適合する長期保管・復旧、正式な再発行、監査と負荷試験が未実施です。**

このデモの「報酬確定」は**架空の計算・承認シミュレーション**であり、法的・経理的な報酬確定ではありません。本番化は上記の検証完了後に別途行ってください。
