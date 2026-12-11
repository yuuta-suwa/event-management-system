# QA_BASELINE_20261211 — Ver.3.4 原本の再実行記録（W0）

- 実行日時：2026-12-11 12:35 UTC（21:35 JST）
- 実行環境：Linux（クラウド検証コンテナ）、Python 3.13.18、Node.js v22.23.5、Chromium（Playwright 1.62.0同梱）
- 依存関係：`requirements.txt -c constraints-tested.txt`（fastapi 0.141.1 / starlette 1.6.0 / pydantic 2.13.4 / pytest 9.2.0 / playwright 1.62.0）
- 注意：原本の検証環境はPython 3.12。本記録は3.13での再実行。資料記載の件数を転記したものではなく、今回実際に実行した結果。

## 1. 原本の保全

| 項目 | 結果 |
|---|---|
| 受領ZIP | `LEI_PAYMENT_VER35_START_FULL_MAC_1.zip` |
| SHA256照合 | `MANIFEST_SHA256.json` 記載の82ファイル全件一致、未記載ファイルなし |
| 保存先 | `lei-style-payment/`（Ver3.4原本・無改変）、`lei-style-payment/docs/ver35_handoff/`（Ver3.5資料・確定画像・無改変） |
| Git | ブランチ `claude/laughing-rubin-nfc45a` のコミット `89db591`「preserve Ver3.4 baseline」が無改変の原本。`git checkout 89db591 -- lei-style-payment` で復元可能 |
| 確定デザイン画像 | `docs/ver35_handoff/assets/approved_dashboard.png`（指示書内の呼称 `approved_frosted_dashboard.png`）SHA256 `c435d30e949dae3b16b90c7fa2bb0d3db422d1537df36906d1feeafbd1c04c17`、1672×941 |
| 機密情報 | `.env` 実体なし（`.env.example` は空値のみ）。トークン形式の文字列検索で該当なし。デモ共通パスワードは架空アカウント用（原本READMEに記載済み） |
| 実データ | DB・証憑はZIPに含まれない（`storage/evidences/.gitkeep` のみ） |

## 2. 自動テスト（ベースライン）

```bash
DEMO_MODE=1 LINE_MODE=dry_run PYTHONPATH=. .venv/bin/python -m pytest -q -rA --junitxml=docs/qa/pytest_baseline_Ver3.4_20261211.xml
node --check web/main.js
node --check web/sw.js
```

| ファイル | 件数 | 成功 | 失敗 |
|---|---:|---:|---:|
| tests/test_mvp.py | 40 | 40 | 0 |
| tests/test_line_integration.py | 30 | 30 | 0 |
| tests/test_management_api.py | 24 | 24 | 0 |
| tests/test_management.py | 19 | 19 | 0 |
| **合計** | **113** | **113** | **0**（skip 0、27.5秒） |

`node --check web/main.js`／`web/sw.js`：構文エラーなし。JUnit XML：`docs/qa/pytest_baseline_Ver3.4_20261211.xml`。

## 3. ブラウザスモーク（変更前画面）

```bash
DEMO_MODE=1 LINE_MODE=dry_run PAYMENT_DB_PATH=<一時DB> PYTHONPATH=. python scripts/seed_ui_demo.py
DEMO_MODE=1 PAYMENT_DB_PATH=<一時DB> CHROMIUM_EXECUTABLE_PATH=/opt/pw-browsers/chromium PYTHONPATH=. \
  python tests/browser_smoke_v34.py --output docs/qa/before_Ver3.4 --report docs/qa/UI_checks_baseline_Ver3.4_20261211.json
```

結果：**53チェック全件成功**（実HTTP、LINE外部送信なし）。変更前画面：`docs/qa/before_Ver3.4/`（PC 1440、16:9、LINE設定、スマホ390）。
iPad 1024／スマホ360の変更前画面は原本スモークの対象外のため未撮影（Ver3.5側は全幅撮影済み）。

## 4. 合格条件の判定

| 条件 | 判定 |
|---|---|
| 旧テスト0失敗 | 合格（113/113） |
| 変更前画面保存 | 合格（5枚） |
| 本番秘密情報・実データなし | 合格 |
| 元ソースを復元可能 | 合格（コミット `89db591`、SHA256照合済み） |
