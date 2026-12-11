# TEST REPORT — Ver.3.5 W1 確定すりガラスUI（PR1：W0＋W1）

- 実行日：2026-12-11（UTC 12:35〜12:56 / JST 21:35〜21:56）
- 環境：Linux検証コンテナ、Python 3.13.18、Node.js v22.23.5、Chromium（Playwright 1.62.0）
- データ：**すべて架空**（`サンプルスタッフ01〜20`等）。LINEは `dry_run`、外部送信・銀行・Push・メール接続なし
- 状態表記：**Ver.3.5 UI（W1）実装・自動検証済み／本番公開不可**。実機（iPhone Safari・Android Chrome・iPad Safari）での確認は未実施

## 1. AS-IS構成（原本から確認した事実）

| 層 | ファイル | 内容 |
|---|---|---|
| API | `server/main.py`（704行） | FastAPI。デモ認証（Cookie＋CSRF）、案件・稼働・成果・交通費・証憑、計算、承認、振込記録、受取、帳票PDF/CSV/ZIP。`DEMO_MODE=1` 以外は起動拒否 |
| 計算 | `server/domain.py` | 報酬計算（デモ用ルール、税は未決裁で社長承認を停止） |
| 照合 | `server/external_csv.py` | 経理CSV 7列の独立照合 |
| 管理集計 | `server/management.py` | 母数（当月有効マスタ在籍者∪既存案件）、6指標、差異/未照合/期日超過、閲覧範囲 |
| 管理API | `server/management_routes.py` | 集計API、LINE設定・連携・キュー、Webhook |
| LINE | `server/line_integration.py`、`scripts/line_worker.py` | 署名検証、Flex、Outbox、Retry Key、予算、dry_run |
| DB | `server/db.py` | SQLite、デモアカウント（staff01/02、admin01、owner01、viewer01） |
| 画面 | `web/index.html`・`main.js`（63KB、1ファイルSPA）・`styles.css`（35KB）・`sw.js` | Vanilla JS、PWA（静的資産のみキャッシュ） |
| テスト | `tests/*.py` | pytest 113件、Playwrightスモーク（`browser_smoke_v34.py`、pytest外） |

| 機能 | タグ |
|---|---|
| 申請・計算・独立CSV照合・双方承認・振込記録・本人受取・権限 | 実装済（架空データ） |
| 税・源泉・単価・交通費円/km | 模擬（未決裁） |
| LINE送信・Web Push・メール・Growth UP・Sheets・銀行・本番DB/認証 | 未接続 |
| 月次対象者・免除、FREE JOB費用、支払期日例外 | 要決裁 |

## 2. 変更ファイルと理由（W1コミット）

| ファイル | 変更 | 理由 |
|---|---|---|
| `web/styles.css` | 末尾にVer.3.5 Frosted Glassレイヤー追加（旧ルールは削除なし） | デザイントークン、すりガラス面、レスポンシブ（1279/1180/1023/767/374）、`@supports not`・`prefers-reduced-transparency`・`prefers-contrast`・`prefers-reduced-motion`・印刷フォールバック |
| `web/main.js` | ナビ・ヘッダー・管理ダッシュボード・本人ホーム描画を置換、期間/事業フィルタ、ドリルダウン、透明効果切替 | 確定画像の情報階層（3KPI→差異→次に確認→6工程→LINE導線）。業務API呼出・フォーム処理は不変 |
| `web/index.html` | `<body class="v35">`、資産バージョン、タイトル、theme-color | 新レイヤー起点・キャッシュ更新 |
| `web/sw.js` | キャッシュ名 `v3-5-0` | 旧CSS/JSの残存防止（API・帳票は従来どおり非キャッシュ） |
| `server/management.py` | 管理者向け `actions` に `reconciliation` を追加（+6行） | 「差異」「未照合」クリック時に該当案件だけを一覧表示するため。件数計算は不変 |
| `server/management_routes.py` | `business` 絞り込み（狭める方向のみ）、`business_options`、`scope_filterable` | 確定画像の事業フィルタ。閲覧専用者の範囲拡大は403 |
| `scripts/seed_ui_design_scenario.py`（新規） | 承認画像の架空数値を既存API経由で生成 | UI-10の矛盾検証と画像比較 |
| `tests/test_ui_v35.py`（新規・19件） | 凍結ファイルSHA256、画像シナリオ整合、フィルタ権限、LINE非影響、静的契約 | 回帰・権限漏れ防止 |
| `tests/browser_smoke_v35.py`（新規・127チェック） | 実HTTP＋Chromium E2E | 6画面幅・3権限・操作・状態・フォールバック |

**変更していないもの（テストで強制）**：`server/domain.py`、`external_csv.py`、`aibl33_routes.py`、`db.py`、`main.py`、`line_integration.py`、`scripts/line_worker.py`（Ver3.4リリースSHA256と一致）。DBスキーマ・マイグレーションなし。

### コンポーネント対応

| 指示書の名称 | 実装（main.js関数／CSSクラス） |
|---|---|
| FrostedSurface | `.frost`、`.frost-panel`（旧 `.panel` 等も同トークン） |
| KpiSummary | `kpiSummary()` ／ `.kpi-summary`（一体パネル・区切り線） |
| PriorityAlert | `priorityAlert()` ／ `.priority-alert.tone-warn/info/ok` |
| NextActionList | `nextActions()`＋`drillList()` ／ `.next-list`、`#dash-drill` |
| MonthlyPipeline | `monthlyPipeline()` ／ `.pipeline`（6工程） |
| ScopeFilter | `scopeFilter()` ／ `#managementPeriodForm`（年月・事業） |
| LINESettingsLink | `lineSettingsLink()` |
| StateBadge | `.pill`、`.count-chip`、`.demo-chip`、`.auto-badge` |

### 表示ルール（データ契約）

- 3KPI：申請済＝`submitted/total`（副：未申請＝`unsubmitted`）、照合一致＝`matched/total`（副：差異`mismatched`・未照合`unreconciled`）、全工程完了＝`complete/total`（副：本人入金確認`receipt_confirmed`）。
- 6工程：申請`submitted`→照合`matched`→本人確認`staff_approved`→社長確認`owner_approved`→振込記録`company_transfer_recorded`→入金確認`receipt_confirmed`。
- 差異と未照合は別行・別色・別文言。未照合行は「うち未申請 n件」を明示（`18−16=2` を未照合として表示しない）。
- 対象0件は専用の「対象案件 0件」表示（「完了」とは表示しない）。読み込み中はスケルトン（ダミー数値なし）。通信失敗は理由＋再読み込み。
- 集計時刻・範囲・対象件数/人数を常時ヘッダーに表示。緑の成功表現は全件完了時のみ。

## 3. テスト実行結果

### 3.1 pytest（既存＋新規）

```bash
DEMO_MODE=1 LINE_MODE=dry_run PYTHONPATH=. .venv/bin/python -m pytest -q -rA --junitxml=docs/qa/pytest_Ver3.5_W1_20261211.xml
node --check web/main.js && node --check web/sw.js
```

| ファイル | 件数 | 成功 | 失敗 |
|---|---:|---:|---:|
| 既存 test_mvp / test_line_integration / test_management_api / test_management | 113 | 113 | 0 |
| 新規 test_ui_v35 | 19 | 19 | 0 |
| **合計** | **132** | **132** | **0**（skip 0、29.6秒） |

`node --check`：main.js／sw.js とも成功。ベースライン（変更前）は `docs/ver35/QA_BASELINE_20261211.md`（113/113）。

### 3.2 ブラウザE2E（実HTTP・Chromium）

```bash
DEMO_MODE=1 LINE_MODE=dry_run PAYMENT_DB_PATH=<新規一時DB> PYTHONPATH=. python scripts/seed_ui_design_scenario.py --period 2026-11
DEMO_MODE=1 PAYMENT_DB_PATH=<同DB> CHROMIUM_EXECUTABLE_PATH=/opt/pw-browsers/chromium PYTHONPATH=. \
  python tests/browser_smoke_v35.py --period 2026-11 --output docs/qa/screens_v35
```

| シナリオ | データ | 結果 | JSエラー/コンソールエラー/想定外HTTP |
|---|---|---|---|
| A：承認画像の数値 | 対象20・申請18・照合16・差異1・未照合3・本人15・社長14・振込13・入金12・完了12 | **127/127成功** | 0 / 0 / 0 |
| B：Ver3.4既存デモ（期日超過あり） | 対象8・申請6・照合4・差異1・未照合3・期日超過1 | **127/127成功** | 0 / 0 / 0 |

レポート：`docs/qa/screens_v35/UI_checks_Ver3.5.json`、`docs/qa/screens_v35_scenarioB/UI_checks_Ver3.5.json`

主なチェック（指示書UI試験との対応）：

| ID | 内容 | 結果 |
|---|---|---|
| UI-01 | 1440/1280で3KPI→差異→次に確認→6工程→LINE導線の順、KPI3・工程6 | 合格 |
| UI-02 | iPad横1024：3KPI横並び、横はみ出し0 | 合格 |
| UI-03 | 390/360：横スクロール0、下部5ナビ、主要操作の高さ・幅44px以上（全幅・全権限） | 合格 |
| UI-04 | フロスト面は白0.78以上で、ブラーなしでも可読。`@supports not`で#f8faffへ | 合格（Chromiumはブラー対応のため非対応環境は静的検査＋不透明度で代替検証） |
| UI-05 | `prefers-contrast:more`・透明効果オフで不透明白パネル | 合格 |
| UI-06 | 未作成/未照合/差異/期日超過/完了/0件/エラー/読込中の区別 | 合格（振込失敗・入金未確認は文言で区別、専用シナリオは未作成） |
| UI-07 | 「確認する」→差異案件のみの一覧（件数一致）→権限内の明細へ遷移 | 合格 |
| UI-08 | 閲覧専用：氏名・案件ID・金額・承認/CSV/案件リンクがDOMに無く、API 403、範囲拡大403 | 合格 |
| UI-09 | 本人ホーム：申請・報酬確認・入金確認の3タスク、管理KPIなし | 合格（申請フロー自体の改善はW2） |
| UI-10 | 20/18/16/12・差異1・未照合3がAPIと一致し `16+1+3=20` | 合格 |
| UI-11 | 年月切替でURL・集計が更新、過去月0件は専用表示 | 合格 |
| UI-12 | 閲覧専用のLINE画面に社長用設定なし | 合格 |
| UI-13 | Tab順（本文へ移動→ナビ→年月→事業→確認する→次に確認行）、フォーカスリング、Enter実行、閉じた後に元の行へフォーカス復帰 | 合格 |
| UI-14 | ガラス効果の負荷 | 一部：実機計測なし。blurはパネル単位に限定、透明効果オフ切替を用意 |
| UI-15 | API 500時の文言＋再読み込み、遅延時スケルトン | 合格 |
| WCAG | `.kpi-sub` `.next-note` `.stage-total` 6.78:1、`.title-meta` 6.51:1（最も濃い背景光と合成して計算） | AA合格 |

### 3.3 旧スモーク `tests/browser_smoke_v34.py`

Ver3.4のDOM（6枚の `.metric-card` 等）を前提とするため、新UIでは最初の検査「owner six summary cards」で**失敗する（想定どおり）**。同等以上の検査は `browser_smoke_v35.py` に移行済み。旧スクリプトは履歴として無改変で保持。

## 4. 権限検査の結果

| 対象 | 画面 | API |
|---|---|---|
| 管理者（owner01） | 3KPI・差異・ドリルダウン・明細遷移・事業フィルタ | 集計200、未知事業422 |
| 閲覧専用（viewer01） | 件数のみ。氏名・案件ID・金額・承認/CSV/案件リンク0件、事業フィルタ固定 | `/api/cases`・`/api/archive`・`/api/owner/line/recipients` 403、範囲外事業403、`actions` 空 |
| 一般利用者（staff01） | 3タスクのみ、管理KPI・LINE・設定ナビなし | 集計403（`business`指定時も403） |
| LINE | 集計関数から `actions`/`business_options` を含めない | テストで確認 |

## 5. 実画面（`docs/qa/`）

- 比較：`compare_approved_vs_v35.png`（上：承認画像、下：実装 1672×941）
- PC：`screens_v35/V35_Dashboard_PC1440.png`、`V35_Dashboard_PC1280.png`、`V35_Dashboard_PC1672_compare.png`
- iPad／タブレット：`V35_Dashboard_iPad1024.png`、`V35_Dashboard_Tablet768.png`
- スマホ：`V35_Dashboard_iPhone390(.png/_viewport.png)`、`V35_Dashboard_Android360(.png/_viewport.png)`
- 状態：`V35_Dashboard_Drill_Mismatch_PC1440.png`、`V35_Dashboard_ZeroState_PC1440.png`、`V35_Dashboard_Error_PC1440.png`、`V35_Dashboard_ReducedTransparency_PC1440.png`、`V35_Dashboard_HighContrast_PC1440.png`
- 権限別：`V35_Dashboard_Viewer_PC1440.png`、`V35_Dashboard_Viewer_iPhone390.png`、`V35_StaffHome_PC1440.png`、`V35_StaffHome_iPhone390.png`、`V35_StaffClaims_iPhone390.png`
- その他：`V35_Statement_PC1440.png`、`V35_Statement_iPhone390.png`、`V35_Line_PC1440.png`、`V35_Line_iPhone390.png`、`V35_Login_iPhone390.png`
- 変更前：`before_Ver3.4/`

## 6. 未実装・制約・要決裁

| 区分 | 内容 |
|---|---|
| 未実施 | 実機（iOS Safari／ホーム画面追加、Android Chrome、iPad Safari）・Firefox。`backdrop-filter`非対応ブラウザでの実描画 |
| 未実施 | 画素単位の画像差分テスト（今回は情報階層・数値・トークンの機械検査＋目視比較） |
| W2以降 | 本人申請フロー（対象月→稼働・成果→交通費→確認→提出）、交通費3方式画面、明細PDF・12ヶ月履歴の再設計、LINE設定画面の詳細デザイン統一、マスタ・監査画面 |
| 既知 | 旧画面（申請・照合、明細、履歴、監査）はトークン追従のみでレイアウトはVer3.4のまま。本人ホームの対象案件は既存仕様どおり「選択中（最新）の案件」 |
| 要決裁 | P0-01〜06（単価・税・独立照合原本・支払期日・本番環境・申請対象者）、P1-02交通費、P1-03/04通知、FREE JOB処理。いずれもコードで仮確定していない |

## 7. ロールバック

```bash
git revert <W1コミット>            # UIとAPI追加分のみ戻る（DB変更なし）
git checkout 89db591 -- lei-style-payment   # 原本へ完全復元
```

## 8. 次工程の提案

1. **PR2（W2）**：本人申請UIのステップ化。既存APIのみ使用、計算・承認ハッシュ不変を `test_ui_v35.py` の凍結検査で継続保証。
2. **PR3（W3）**：マスタCSV取込／手入力の「提案」モデル（適用不可フラグ、期間重複検査）。経理7列CSVとは別契約。
3. **PR4（W4＋W5）**：通知outboxの表示改善とdry_run検証、FREE JOB独立台帳（報酬と非連動）。
4. **PR5（W6＋W7）**：GitHub Actions（非公開リポジトリ確認後）、PostgreSQL移行設計書。
5. 並行：実機3機種での目視・操作確認、デザイン決裁者による比較画像の承認（P1-07）。
