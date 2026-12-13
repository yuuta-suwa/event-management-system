# LEI STYLE 報酬申請＆管理システム Ver.3.4

**管理側LINE通知・管理ダッシュボード・UI刷新版／2026-12-09**

Ver.3.3を継承した架空データ用のローカル検証版です。今回のLINE通知は管理者・岡田メンター・指定マネジャー等の少人数向け。通知の受信だけで承認・金額変更の権限を付けません。

## 提出資料

- `docs/DEVELOPMENT_INSTRUCTIONS_Ver3.4.md`：開発指示・構造・業務・権限・残課題。
- `docs/UI_DESIGN_GUIDE_Ver3.4.md`：色、余白、画面、スマホ、操作の設計基準。
- `docs/EMAIL_SETUP.md`：メール通知（Ver.3.5でLINEから仕様変更）の宛先登録・確認・文面・停止の手順。
- `docs/TEST_REPORT_Ver3.4.md`：実行した試験と未実施の範囲。
- `docs/API_ENDPOINTS_Ver3.4.md` と `docs/openapi_Ver3.4.json`：API一覧・入出力。
- `CLAUDE.md`：開発継続時の不変条件。

## Ver.3.5 UI（W1）— 確定すりガラスUI【開発中・本番公開不可】

2026-12-11、Ver3.4を継承して確定デザイン（`docs/ver35_handoff/assets/approved_dashboard.png`）のUIを実装しました。報酬計算・税額・承認ハッシュ・DBスキーマは変更していません（凍結ファイルのSHA256を自動テストで検査）。

- 記録：`docs/ver35/QA_BASELINE_20261211.md`（変更前113/113）、`docs/ver35/ADR-0001_ver35_ui_phase.md`、`docs/ver35/TEST_REPORT_Ver3.5_W1.md`（変更後132/132、E2E 127/127）
- 実画面：`docs/qa/screens_v35/`、比較画像 `docs/qa/compare_approved_vs_v35.png`

```bash
# 承認画像と同じ架空数値で画面を確認（新しい一時DBを使う）
DEMO_MODE=1 EMAIL_MODE=dry_run PAYMENT_DB_PATH=/tmp/lei-design.sqlite3 PYTHONPATH=. .venv/bin/python scripts/seed_ui_design_scenario.py --period 2026-11
PAYMENT_DB_PATH=/tmp/lei-design.sqlite3 bash scripts/run_demo.sh   # http://127.0.0.1:8765/?period=2026-11
# ブラウザE2E
DEMO_MODE=1 PAYMENT_DB_PATH=/tmp/lei-design.sqlite3 PYTHONPATH=. .venv/bin/python tests/browser_smoke_v35.py --period 2026-11
```

### 動作確認用デモ（Vercel・オーナー指示により2026-12-12追加）

- Vercelプロジェクト `lei-style-payment-demo`（既存の event-management-system とは別アプリ）。`https://lei-style-payment-demo.vercel.app`
- Vercel Authentication を全URL（`all`）で有効化。チームメンバーと、期限付きで共有された人だけが閲覧できる（共有手順：`docs/ver35/MENTOR_ACCESS_Ver3.5.md`）。架空データ専用。実在の個人情報・報酬データは入力しない。
- `vercel_app.py` が `DEMO_MODE=1`・`EMAIL_MODE=dry_run` を強制する。メール送信の仕組み自体が無く、銀行・メール・Push・Supabaseへは接続しない。
- DBと証憑は `/tmp`（インスタンスごと）。ログイン状態は署名付きCookieで全インスタンスに引き継ぐ（D-01の暫定修正）。書込みはインスタンス間で共有されず、起動・再デプロイで架空シナリオに戻る（D-02、共有DB化で解消予定）。
- 本番URL検証の結果：`docs/ver35/TEST_REPORT_Ver3.5_Remote_20261212.md`。本番化設計：`docs/ver35/PRODUCTION_DESIGN_Ver3.5.md`。

### 仕様変更：LINE通知 → メール通知（2026-12-13・オーナー決定）

- LINE通知（連携コード・Webhook・Flex・LINEワーカー）を完全に削除し、メール通知に置き換えた。対象は管理側（件数の集計のみ）と申請者（本人の手続き状況と次にやること。金額なし）。
- 今回の範囲は「宛先登録＋確認コード＋文面確認」まで。**メールの実送信は未実装**（送信ライブラリ・SMTP接続なし。`EMAIL_MODE=live` は拒否）。
- 追加テーブル：`email_recipients`・`email_verify_codes`・`email_outbox`（起動時に `CREATE TABLE IF NOT EXISTS`）。計算・税額・承認ハッシュのファイルは無変更。`server/main.py` は起動処理・/health・閲覧専用者の許可APIの6行のみ変更（メンター確認事項）。
- 詳細：`docs/EMAIL_SETUP.md`

## 起動とテスト

Python 3.11以上を想定、検証環境は3.12。依存関係取得にはネットワークが必要です。

```bash
bash scripts/run_demo.sh
bash scripts/run_tests.sh
```

ブラウザは `http://127.0.0.1:8765` 。ループバック専用です。既存venvで依存関係を合わせる場合：

```bash
.venv/bin/python -m pip install -r requirements.txt -c constraints-tested.txt
```

constraintsは検証時のバージョン記録です。ハッシュ固定ロックや脆弱性診断ではありません。

## デモアカウント

| ID | 用途 |
|---|---|
| staff01 / staff02 | 申請者。自分の案件のみ |
| admin01 | 操作管理者 |
| owner01 | 社長・最終承認・管理側メール通知先の有効化 |
| viewer01 | 通信事業の集計閲覧専用。金融API・個別帳票は不可 |

共通パスワードは `Demo-Only!2026` 。架空アカウントです。実在するメンター等のアカウントを作成したものではありません。

画面に複数工程を表示する場合は、新しい検証DBへシナリオを作成します。既存案件があれば上書きせず停止します。

```bash
DEMO_MODE=1 EMAIL_MODE=dry_run PAYMENT_DB_PATH=/tmp/lei-ui-demo.sqlite3 PYTHONPATH=. python3 scripts/seed_ui_demo.py
PAYMENT_DB_PATH=/tmp/lei-ui-demo.sqlite3 bash scripts/run_demo.sh
```

## 今回の実装

未作成申請を含む母数、6つの管理指標、閲覧専用者の範囲制限、PC／スマホのUIを追加しました。（Ver.3.4時点のLINE通知はVer.3.5でメール通知へ仕様変更し、削除済み）

## 実接続の状態

| 対象 | 現状 |
|---|---|
| Eメール | 宛先登録・確認コード・文面確認・送信待ち記録（dry_run）のみ。実送信なし・送信基盤未選定 |
| LINE | Ver.3.5で削除（メール通知へ仕様変更） |
| Web Push | 既存キュー／構成のみ。実配信なし |
| Growth UP | 架空日報取込のみ |
| 経理 | CSV内訳照合。原本出所の真正性は別途必要 |
| Google Sheets | 4種類CSV。自動同期なし |
| 銀行 | 接続なし。経理が外部実行、管理者が記録 |
| 本番基盤 | 未移行。SQLite・デモ認証 |

`.env.example`は設定名の資料で、自動読込しません。秘密情報はプロセスマネジャー等から注入してください。DEMO_MODEを変更して公開する方法は本番移行ではありません。現在のWebアプリはデモ以外の起動を拒否します。

## 残課題

本番認証・MFA、正式な税務／報酬ルール、DB移行・データ分離、証憑原本・長期保存・復元、実機通知、負荷検証、正式な差異解消・訂正工程が必要です。メールの実送信（送信基盤・送信ドメイン認証・配信停止・バウンス処理）と、完了通知の手動再発行UIも未実装です。

デモDB、アップロード証憑、実秘密情報、依存ライブラリ本体はZIPへ含めません。旧README／CLAUDEは `docs/*_Ver3.3_history.md` に保存しています。旧資料は当時の履歴として扱い、最新版の実装状態はVer.3.4資料を参照してください。
