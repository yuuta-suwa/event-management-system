# ADR-0001 Ver.3.5 UIフェーズの基本方針

- 状態：採用（2026-12-11）
- 範囲：W0（現状保全）＋W1（確定すりガラスUI）

## 決定

1. **既存FastAPI／SQLite／Vanilla JS／PWAを維持する。** Next.js等への移行はしない。リポジトリ直下の別アプリ（Next.js製イベント管理）とは独立した `lei-style-payment/` で開発し、互いのビルド・lintへ影響させない（直下の `eslint.config.mjs`／`tsconfig.json` で除外）。
2. **正式計算を凍結する。** `server/domain.py`、`server/external_csv.py`、`server/aibl33_routes.py`、`server/db.py`、`server/main.py`、`server/line_integration.py`、`scripts/line_worker.py` はVer3.4リリースのSHA256と一致することを自動テスト（`tests/test_ui_v35.py`）で強制する。税額・承認ハッシュ・状態遷移・報酬マスタ・FREE JOB費用はこのフェーズで変更しない。DBマイグレーションは作成しない。
3. **デザイン原本を固定する。** `docs/ver35_handoff/assets/approved_dashboard.png`（SHA256 `c435d30e…4c17`）を唯一の外観基準とし、画像自体は変更しない。UIは画像を貼らずHTML/CSS/JSのセマンティック要素で実装する。
4. **数値はAPI集計のみ。** 画像内の18/20・16/20・12/20を定数で持たない。画像と同じ架空数値は `scripts/seed_ui_design_scenario.py` が既存APIを通して生成し、集計関数の結果として表示する。
5. **サーバー変更は表示に必要な最小限。**
   - `server/management.py`：管理者向け `actions` に表示専用の `reconciliation`（matched / mismatch / unreconciled）を追加。件数計算・相互排他ルールは不変。閲覧専用者とLINEには従来どおり `actions` を返さない。
   - `server/management_routes.py`：`GET /api/management/summary` に任意の `business` 絞り込みを追加。DB由来の閲覧範囲を**狭めることだけ**ができ、閲覧専用者が範囲外を指定すると403、未知の事業は422。`business_options`／`scope_filterable` を返却に追加。
6. **CSSは追加レイヤー方式。** 旧CSSは削除せず、`<body class="v35">` を起点にした高詳細度の新レイヤーで上書きする（カスケード衝突を詳細度で解消、旧画面も新トークンに追従）。

## 理由

既存の会計・照合・承認ロジックと113件のテストを作り直さずに、UIだけを段階適用するため。凍結ファイルのハッシュ検査により、UI変更と同時に金額・税・承認が変わっていないことを機械的に証明できる。

## 影響・ロールバック

- ロールバック：`git revert <W1コミット>`、または `git checkout 89db591 -- lei-style-payment/web lei-style-payment/server/management.py lei-style-payment/server/management_routes.py`。DB変更がないためデータ移行は不要。
- PWA：キャッシュ名を `lei-payment-demo-v3-5-0` に更新。APIと帳票は従来どおりキャッシュしない。

## 未決（本ADRで決めないこと）

報酬単価、税・源泉・端数、交通費円/km、支払期日、月次申請対象者・免除、FREE JOB費用の処理、本番認証・DB・LINE実送信。
